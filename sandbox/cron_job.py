#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
from pathlib import Path

def run(cmd: list[str], capture: bool = False) -> str:
    """Run a shell command and raise an error if it fails."""
    result = subprocess.run(cmd, check=True, text=True, capture_output=capture)
    return result.stdout.strip() if capture else ""

def get_workdir(image_tag: str, default: str = "/app") -> str:
    """Extract WorkingDir from an image's config."""
    raw = run(["docker", "inspect", image_tag], capture=True)
    config = json.loads(raw)[0]["Config"]
    return config.get("WorkingDir") or default

def build_combined_image(
    repo_url: str,
    agent_image: str,
    final_image: str,
    push: bool = False,
) -> None:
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

            repo_workdir = get_workdir(base_temp_tag, default="/app")
            agent_workdir = get_workdir(agent_image, default="/opt/agent")

            print(f"   -> Target Repo Dir: {repo_workdir}")
            print(f"   -> Agent Dir:       {agent_workdir}")

            combined_dockerfile = work_dir / "Dockerfile.combined"
            combined_dockerfile.write_text(
                f"""FROM {base_temp_tag} AS base

# Copy the Node.js runtime and compiled agent files from the pre-built agent image
COPY --from={agent_image} /usr/local/bin/node /usr/local/bin/node
COPY --from={agent_image} {agent_workdir} {agent_workdir}

# Set working directory to the target repository so sb.exec() runs inside the repo
WORKDIR {repo_workdir}
ENV TARGET_DIR={repo_workdir}
ENV AGENT_DIR={agent_workdir}

# Clear any ENTRYPOINT from the target repo so Modal Sandbox manages execution cleanly
ENTRYPOINT []
CMD ["sleep", "infinity"]
""",
                encoding="utf-8",
            )

            print(f"4. Building final combined image: {final_image}...")
            run(["docker", "build", "-f", str(combined_dockerfile), "-t", final_image, str(work_dir)])

            if push:
                print(f"5. Pushing {final_image} to registry...")
                run(["docker", "push", final_image])

            print(f"Done! Image ready: {final_image}")

        finally:
            subprocess.run(
                ["docker", "rmi", "-f", base_temp_tag],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(f"Usage: python3 {sys.argv[0]} <repo_url> <agent_image_url> [final_image_name] [--push]")
        sys.exit(1)

    push_flag = "--push" in sys.argv
    positional = [arg for arg in sys.argv[1:] if arg != "--push"]

    build_combined_image(
        positional[0],
        positional[1],
        positional[2] if len(positional) > 2 else "combined-app:latest",
        push=push_flag,
    )


# python3 cron_job.py \
#   https://github.com/bartwroblewski/flaky-bench \
#   ghcr.io/bartwroblewski/flaky-remediator-agent:latest \
#   flaky-bench-with-agent:v2

#  Correct invocation:                                                                                                                                                                          
                                                                                                                                                                                              
# docker run --rm -it --env-file agent/.env flaky-bench-with-agent:v1 "Run the test suite, identify the flaky test, and fix it."                                                                                                                                                                               
                                                                                                                                                                                              
#  Notes:                                                                                                                                                                                       
#  - The prompt must be an argument (or PROMPT env var); without it you always get the usage line.                                                                                              
#  - LLM_MODEL was baked into the image at build time by build_sandbox_image.py, but API_KEY was not (the agent reads credentials only from env), so you must pass -e API_KEY=... or --env-file 
#    agent/.env.                                                                                                                                                                                
#  - -it only matters if you want a TTY; the agent just runs the prompt non-interactively, so -i alone (or nothing) is fine.                                                                    
#  - If you want to keep a copy of the output, drop --rm or redirect: docker run ... "prompt" 2>&1 | tee run.log.    
