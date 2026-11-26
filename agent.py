import os
import sys
import json
import subprocess
from typing import Optional
from pydantic_ai import Agent, RunContext
from pydantic import BaseModel, Field

# Define output model for the agent response
class RemediationResult(BaseModel):
    root_cause: str = Field(description="Detailed explanation of why the test was failing or flaky.")
    remediation_applied: str = Field(description="Description of the code changes made to fix the flakiness.")
    success: bool = Field(description="Whether the remediation was successfully verified with passing tests.")

# Initialize PydanticAI agent with Gemini
model_name = os.getenv("GEMINI_MODEL", "google-cloud:gemini-3.8-flash")
agent = Agent(
    model_name,
    result_type=RemediationResult,
    system_prompt=(
        "You are an expert AI software engineer and test reliability specialist. "
        "Your task is to investigate and remediate flaky or failing tests in a Python repository. "
        "You have access to tools to read files, write/fix files, run pytest, and execute git/shell commands. "
        "Analyze the failure report, inspect the codebase, identify the root cause of flakiness (e.g. shared state, "
        "order dependency, cleanup issues, timing, etc.), apply a robust fix, and verify it by running pytest."
    )
)

@agent.tool
def read_file(ctx: RunContext[None], file_path: str) -> str:
    """Read the contents of a file in the repository."""
    try:
        path = os.path.normpath(file_path)
        if os.path.isabs(path) or path.startswith(".."):
            return "Error: Accessing files outside the repository is not allowed."
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        return f"Error reading file {file_path}: {e}"

@agent.tool
def write_file(ctx: RunContext[None], file_path: str, content: str) -> str:
    """Write or overwrite a file in the repository with remediated code."""
    try:
        path = os.path.normpath(file_path)
        if os.path.isabs(path) or path.startswith(".."):
            return "Error: Writing files outside the repository is not allowed."
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return f"Successfully wrote to {file_path}"
    except Exception as e:
        return f"Error writing file {file_path}: {e}"

@agent.tool
def run_pytest(ctx: RunContext[None], test_path: Optional[str] = None) -> str:
    """Run pytest on the repository or a specific test path to verify test outcomes."""
    try:
        cmd = ["pytest", "-v"]
        if test_path:
            cmd.append(test_path)
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        output = f"Exit Code: {result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        return output
    except Exception as e:
        return f"Error running pytest: {e}"

@agent.tool
def run_shell(ctx: RunContext[None], command: str) -> str:
    """Run a safe shell command (e.g. git status, git diff) in the repository."""
    # Restrict to safe inspection/git commands
    allowed_prefixes = ("git ", "pytest", "python -m pytest", "ls", "find")
    if not any(command.strip().startswith(prefix) for prefix in allowed_prefixes):
        return f"Error: Command '{command}' is not allowed for security reasons."
    try:
        result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=60)
        return f"Exit Code: {result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    except Exception as e:
        return f"Error executing shell command: {e}"

def main():
    payload_str = os.getenv("FAILURE_PAYLOAD")
    if not payload_str:
        if len(sys.argv) > 1:
            with open(sys.argv[1], "r", encoding="utf-8") as f:
                payload_str = f.read()
        else:
            print("Error: No failure payload provided via FAILURE_PAYLOAD env var or file argument.", file=sys.stderr)
            sys.exit(1)

    try:
        payload = json.loads(payload_str)
    except Exception as e:
        print(f"Error parsing JSON payload: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Received failure report for repository: {payload.get('repository')}")
    print(f"Commit: {payload.get('commit')}, Run ID: {payload.get('run_id')}")
    failures = payload.get("failures", [])
    print(f"Number of test failures to investigate: {len(failures)}")

    prompt = (
        f"Please investigate and remediate the following test failures in the current repository:\n\n"
        f"Repository: {payload.get('repository')}\n"
        f"Commit: {payload.get('commit')}\n"
        f"Run ID: {payload.get('run_id')}\n\n"
        f"Failures:\n{json.dumps(failures, indent=2)}\n\n"
        "Instructions:\n"
        "1. Inspect the failing test files and source files involved using read_file.\n"
        "2. Run pytest to reproduce or check current test status.\n"
        "3. Identify the root cause of the flakiness (e.g., shared state, order dependency, cleanup issues).\n"
        "4. Fix the code or test using write_file.\n"
        "5. Verify the fix using run_pytest or run_shell.\n"
        "6. Return the structured RemediationResult."
    )

    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("Warning: GEMINI_API_KEY environment variable is not set.", file=sys.stderr)

    print("Running PydanticAI agent with Gemini...")
    result = agent.run_sync(prompt)
    
    print("\n=== Remediation Result ===")
    print(json.dumps(result.data.model_dump(), indent=2))

    # Output for GitHub Actions workflow output / summary
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.getenv("GITHUB_STEP_SUMMARY"), "a", encoding="utf-8") as f:
            f.write(f"### 🤖 Flaky Test Remediation Report\n\n")
            f.write(f"- **Repository:** {payload.get('repository')}\n")
            f.write(f"- **Success:** {result.data.success}\n\n")
            f.write(f"#### Root Cause\n{result.data.root_cause}\n\n")
            f.write(f"#### Remediation Applied\n{result.data.remediation_applied}\n")

    if not result.data.success:
        sys.exit(1)

if __name__ == "__main__":
    main()
