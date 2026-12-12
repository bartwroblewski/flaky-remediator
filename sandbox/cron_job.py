#!/usr/bin/env python3
import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

def run(cmd: list[str], capture: bool = False) -> str:
    """Run a shell command and raise an error if it fails."""
    result = subprocess.run(cmd, check=True, text=True, capture_output=capture)
    return result.stdout.strip() if capture else ""

def inspect_image(image_tag: str) -> dict:
    """Extract WorkingDir, Entrypoint, and Cmd metadata from an image."""
    raw = run(["docker", "inspect", image_tag], capture=True)
    config = json.loads(raw)[0]["Config"]
    entrypoint = config.get("Entrypoint") or []
    cmd = config.get("Cmd") or []
    args = entrypoint + cmd

    return {
        "workdir": config.get("WorkingDir") or "/app",
        "args": args,
        "full_cmd": " ".join(shlex.quote(part) for part in args),
    }

def build_combined_image(repo_url: str, agent_image: str, final_image: str) -> None:
    base_temp_tag = "temp-target-repo:build"

    with tempfile.TemporaryDirectory() as tmp:
        work_dir = Path(tmp)
        repo_dir = work_dir / "repo"

        try:
            print(f"1. Cloning target repository: {repo_url}...")
            run(["git", "clone", "--depth", "1", repo_url, str(repo_dir)])

            print("2. Building base image from target repository Dockerfile...")
            run(["docker", "build", "-t", base_temp_tag, str(repo_dir)])

            print(f"3. Pulling pre-built agent image: {agent_image}...")
            run(["docker", "pull", agent_image])

            repo_info = inspect_image(base_temp_tag)
            agent_info = inspect_image(agent_image)

            if not agent_info["args"]:
                raise ValueError(f"Agent image {agent_image} has no Entrypoint or Cmd defined.")

            print(f"   -> Target Repo Dir: {repo_info['workdir']}")
            print(f"   -> Agent Command:   {agent_info['full_cmd']} (from {agent_info['workdir']})")

            # Build dynamic COPY instructions from the inspected agent image
            copy_lines = []
            if agent_info["workdir"] != "/":
                copy_lines.append(
                    f"COPY --from={agent_image} {agent_info['workdir']} {agent_info['workdir']}"
                )

            # Copy the runtime binary if the agent entrypoint uses node or an absolute binary path
            runtime = agent_info["args"][0]
            if runtime == "node":
                copy_lines.append(f"COPY --from={agent_image} /usr/local/bin/node /usr/local/bin/node")
            elif runtime.startswith("/"):
                copy_lines.append(f"COPY --from={agent_image} {runtime} {runtime}")

            copy_block = "\n".join(copy_lines)
            entrypoint_json = json.dumps(agent_info["args"])

            combined_dockerfile = work_dir / "Dockerfile.combined"
            combined_dockerfile.write_text(
                f"""FROM {base_temp_tag} AS base

{copy_block}

# Place the agent directly inside the target repository's working directory
WORKDIR {repo_info['workdir']}
ENV TARGET_DIR={repo_info['workdir']}

# Run the agent directly as PID 1 when the container starts
ENTRYPOINT {entrypoint_json}
""",
                encoding="utf-8",
            )

            print(f"4. Building final combined image: {final_image}...")
            run(["docker", "build", "-f", str(combined_dockerfile), "-t", final_image, str(work_dir)])
            print(f"Done! Run your agent with: docker run --rm -it {final_image}")

        finally:
            subprocess.run(["docker", "rmi", "-f", base_temp_tag], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(f"Usage: python3 {sys.argv[0]} <repo_url> <agent_image_url> [final_image_name]")
        sys.exit(1)

    build_combined_image(
        sys.argv[1],
        sys.argv[2],
        sys.argv[3] if len(sys.argv) > 3 else "combined-app:latest",
    )

# python3 cron_job.py \
#   https://github.com/bartwroblewski/flaky-bench \
#   ghcr.io/bartwroblewski/flaky-remediator-agent:latest \
#   flaky-bench-with-agent:v1 

#  Correct invocation:                                                                                                                                                                          
                                                                                                                                                                                              
# docker run --rm -it --env-file agent/.env flaky-bench-with-agent:v1 "Run the test suite, identify the flaky test, and fix it."                                                                                                                                                                               
                                                                                                                                                                                              
#  Notes:                                                                                                                                                                                       
#  - The prompt must be an argument (or PROMPT env var); without it you always get the usage line.                                                                                              
#  - LLM_MODEL was baked into the image at build time by build_sandbox_image.py, but API_KEY was not (the agent reads credentials only from env), so you must pass -e API_KEY=... or --env-file 
#    agent/.env.                                                                                                                                                                                
#  - -it only matters if you want a TTY; the agent just runs the prompt non-interactively, so -i alone (or nothing) is fine.                                                                    
#  - If you want to keep a copy of the output, drop --rm or redirect: docker run ... "prompt" 2>&1 | tee run.log.    
