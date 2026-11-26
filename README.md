# Flaky Remediator Agent 🤖🧪

An autonomous PydanticAI agent powered by Google Gemini (`gemini-3.8-flash`) that runs inside GitHub Actions to investigate, remediate, and fix flaky or failing tests from other GitHub repositories.

By hosting the agent inside GitHub Actions (triggered via `repository_dispatch` or `workflow_dispatch`), you keep compute costs down while leveraging Gemini's code intelligence and tool execution (reading files, fixing code, running pytest).

---

## Architecture

1. **Test Failure Collection (Other Repo)**: Another repository (e.g., `bartwroblewski/flaky-bench`) runs its test suite. If a test fails, a GitHub workflow collects the failure report JSON.
2. **Dispatch Payload**: The other repo triggers this repository (`bartwroblewski/flaky-remediator`) via GitHub `repository_dispatch` sending a JSON payload containing `run_id`, `repository`, `commit`, and `failures`.
3. **Agent Workspace**: GitHub Actions checks out the target repository and the remediator agent, sets up Python, and installs dependencies.
4. **PydanticAI + Gemini Agent**: `agent.py` executes using `google-cloud:gemini-3.8-flash`. The agent has tools to:
   - Read failing test files and source files (`read_file`).
   - Modify code to fix flakiness, e.g. state pollution, order dependency, mock leakage (`write_file`).
   - Run `pytest` to verify the fix (`run_pytest`).
   - Execute git/shell diagnostics (`run_shell`).
5. **Auto-Remediation PR**: If successful, the workflow automatically commits the fix, pushes a branch, and opens a Pull Request on the target repository.

---

## Payload Format

The agent expects a JSON payload structured as follows:

```json
{
  "run_id": "45609553963",
  "repository": "bartwroblewski/flaky-bench",
  "commit": "cfc279af2ef6a796c7fc90fed6f3035bdefc14cd",
  "failures": [
    {
      "test": "tests.test_bank.test_audit_summary",
      "message": "AssertionError: assert 'DEPOSIT:Alice:50.0' == ''",
      "traceback": "def test_audit_summary():\n..."
    }
  ]
}
```

---

## Setup & Configuration

### 1. Secrets Required in `flaky-remediator`
- `GEMINI_API_KEY`: Your Google Gemini API Key.
- `GH_PAT` (Optional): A Personal Access Token (or GitHub App token) with repo scope if you want to push branches and open PRs across different repositories. (If repositories are in the same organization/user and permissions allow, `GITHUB_TOKEN` may work).

### 2. Triggering from Another Repository
In your other repository's workflow (when tests fail), send a `repository_dispatch` request:

```yaml
- name: Notify Flaky Remediator Agent
  if: failure()
  uses: peter-evans/repository-dispatch@v3
  with:
    token: ${{ secrets.GH_PAT }}
    repository: bartwroblewski/flaky-remediator
    event-type: remediate-flaky-test
    client-payload: >
      {
        "run_id": "${{ github.run_id }}",
        "repository": "${{ github.repository }}",
        "commit": "${{ github.sha }}",
        "failures": [
          {
            "test": "tests.test_bank.test_audit_summary",
            "message": "AssertionError: assert 'DEPOSIT:Alice:50.0' == ''",
            "traceback": "..."
          }
        ]
      }
```

---

## Local Development & Testing

1. Create a virtual environment and install dependencies:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Run the agent locally against a test payload:
   ```bash
   export GEMINI_API_KEY="your-gemini-api-key"
   export FAILURE_PAYLOAD='{"run_id":"123","repository":"bartwroblewski/flaky-bench","commit":"main","failures":[]}'
   python agent.py
   ```
