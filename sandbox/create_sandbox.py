import json
import os
import sys

from dotenv import load_dotenv
import modal

import consts

secret = modal.Secret.from_dotenv()

app = modal.App.lookup(consts.FLAKY_REMEDIATOR_APP_NAME, create_if_missing=True)

AGENT_REPO_URL = "https://github.com/bartwroblewski/flaky-remediator.git"
AGENT_REPO_DIR = "/tmp/agent-repo"
TARGET_REPO_DIR = "/app"

agent_payload = {
    "job_id": "140171144437",
    "repo": "bartwroblewski/flaky-bench",
}
target_repo_url = f"https://github.com/{agent_payload['repo']}.git"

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
    # Sync the target repo's git history into /app.
    target_sync_process = sb.exec(
        "bash",
        "-lc",
        (
            "set -euxo pipefail; "
            f"TARGET_REPO_DIR={TARGET_REPO_DIR}; "
            f"TARGET_REPO_URL={target_repo_url}; "
            "if [ -n \"${GH_TOKEN:-}\" ]; then "
            "  ASKPASS=\"$(mktemp)\"; "
            "  cat > \"$ASKPASS\" <<'EOF'\n"
            "#!/bin/sh\n"
            "case \"$1\" in\n"
            "  *Username*) printf '%s\\n' \"x-access-token\" ;;\n"
            "  *) printf '%s\\n' \"${GH_TOKEN:-}\" ;;\n"
            "esac\n"
            "EOF\n"
            "  chmod 700 \"$ASKPASS\"; "
            "  export GIT_ASKPASS=\"$ASKPASS\"; "
            "  export GIT_TERMINAL_PROMPT=0; "
            "  trap 'rm -f \"$ASKPASS\"' EXIT; "
            "fi; "
            "rm -rf /tmp/target-repo; "
            "git clone --no-checkout \"$TARGET_REPO_URL\" /tmp/target-repo; "
            "mkdir -p \"$TARGET_REPO_DIR\"; "
            "rm -rf \"$TARGET_REPO_DIR/.git\"; "
            "cp -a /tmp/target-repo/.git \"$TARGET_REPO_DIR/.git\"; "
            "rm -rf /tmp/target-repo; "
            "if [ -f \"$TARGET_REPO_DIR/requirements.txt\" ]; then "
            "  python3 -m pip install --no-cache-dir --disable-pip-version-check --no-input -r \"$TARGET_REPO_DIR/requirements.txt\"; "
            "fi"
        ),
        timeout=600,
        stderr=modal.stream_type.StreamType.STDOUT,
    )
    print_process_output(target_sync_process)

    # Clone and build the agent inside the sandbox so agent code changes do not
    # require rebuilding the Modal image.
    sync_process = sb.exec(
        "bash",
        "-lc",
        (
            "set -euxo pipefail; "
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
        "python3",
        "/opt/agent/scripts/run_flaky_agent.py",
        json.dumps(agent_payload),
        timeout=600,
        stderr=modal.stream_type.StreamType.STDOUT,
    )
    print_process_output(p)
finally:
    sb.terminate()
