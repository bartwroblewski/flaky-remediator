
import os
import sys

from dotenv import load_dotenv
import modal

import consts

secret = modal.Secret.from_dotenv()

app = modal.App.lookup(consts.FLAKY_REMEDIATOR_APP_NAME, create_if_missing=True)

AGENT_REPO_URL = "https://github.com/bartwroblewski/flaky-remediator.git"
AGENT_REPO_DIR = "/tmp/agent-repo"

image = modal.Image.from_name(consts.FLAKY_REMEDIATOR_AGENT_RUNTIME_IMAGE_NAME)
sb = modal.Sandbox.create(app=app, image=image, secrets=[secret])


def print_process_output(process: modal.container_process.ContainerProcess) -> None:
    for line in process.stdout:
        # Avoid double newlines when streaming output.
        print(line, end="", flush=True)
    process.wait()
    if process.returncode != 0:
        raise RuntimeError(f"[sandbox] command exited with code {process.returncode}")


try:
    # Clone and build the agent inside the sandbox so agent code changes do not
    # require rebuilding the Modal image.
    sync_process = sb.exec(
        "bash",
        "-lc",
        (
            "set -euo pipefail; "
            f"rm -rf {AGENT_REPO_DIR}; "
            f"git clone --depth 1 {AGENT_REPO_URL} {AGENT_REPO_DIR}; "
            f"cp -a {AGENT_REPO_DIR}/agent/. /opt/agent/; "
            "cd /opt/agent; "
            "npm install --no-audit --no-fund; "
            "npm run build"
        ),
        timeout=600,
        stderr=modal.stream_type.StreamType.STDOUT,
    )
    print_process_output(sync_process)

    p = sb.exec(
        "node",
        "/opt/agent/dist/index.js",
        # "how are you?",
        "fix job id 140171144437 and publish a PR. As a side quest, analyze your pi session (the work you are doing (tools etc)) and tell me how we can optimize your work to reduce token usage, make you faster, more deterministic etc. E.g. what specific tools, prompts, workdirs etc. would be useful for you. I want you to be an agent specializing in flaky test remediation",
        timeout=240,
        # stderr=modal.stream_type.STDOUT,
    )
    print_process_output(p)
finally:
    sb.terminate()