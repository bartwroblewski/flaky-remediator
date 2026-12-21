import argparse
import hashlib
import json
import os
import sys
import uuid

from dotenv import load_dotenv
import modal

import consts

secret = modal.Secret.from_dotenv()

app = modal.App.lookup(consts.FLAKY_REMEDIATOR_APP_NAME, create_if_missing=True)

AGENT_REPO_URL = "https://github.com/bartwroblewski/flaky-remediator.git"
AGENT_REPO_DIR = "/tmp/agent-repo"
TARGET_REPO_DIR = "/app"

parser = argparse.ArgumentParser()
parser.add_argument(
    "--session-id",
    default=os.environ.get("FLAKY_SESSION_ID"),
    help="Session ID used to persist/restore a filesystem snapshot",
)
parser.add_argument(
    "--prompt",
    default=None,
    help="Optional task prompt passed to the agent (defaults to built-in prompt)",
)
parser.add_argument(
    "--repo",
    default=os.environ.get("FLAKY_REPO", "bartwroblewski/flaky-bench"),
    help="Target repository in OWNER/REPO form",
)
args = parser.parse_args()
session_id = args.session_id or f"sess_{uuid.uuid4().hex[:8]}"

agent_payload = {
    "job_id": "154347102705",
    "repo": args.repo,
}
if args.prompt:
    agent_payload["prompt"] = args.prompt
target_repo_url = f"https://github.com/{agent_payload['repo']}.git"


def sandbox_name_for_session(value: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in value)
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
    return f"session-{safe[:40] or 'session'}-{digest}"[:64]


sandbox_name = sandbox_name_for_session(session_id)
snapshot_store = modal.Dict.from_name(
    consts.FLAKY_REMEDIATOR_SNAPSHOT_STORE_NAME,
    create_if_missing=True,
)
base_image = modal.Image.from_name(consts.FLAKY_REMEDIATOR_AGENT_RUNTIME_IMAGE_NAME)
stored_snapshot_id = snapshot_store.get(session_id)
restored = False
def create_sandbox(image: modal.Image) -> modal.Sandbox:
    try:
        return modal.Sandbox.create(
            app=app,
            image=image,
            secrets=[secret],
            name=sandbox_name,
        )
    except modal.exception.AlreadyExistsError as exc:
        raise RuntimeError(
            f"Session {session_id} is already running "
            f"(sandbox name {sandbox_name!r} exists)"
        ) from exc


try:
    if stored_snapshot_id:
        print(
            f"[session] restoring {session_id} from snapshot {stored_snapshot_id}",
            flush=True,
        )
        try:
            sb = create_sandbox(modal.Image.from_id(stored_snapshot_id))
            restored = True
        except modal.exception.NotFoundError:
            print(
                f"[session] snapshot {stored_snapshot_id} is missing/expired; starting fresh",
                file=sys.stderr,
                flush=True,
            )
            sb = create_sandbox(base_image)
    else:
        print(f"[session] starting new session {session_id}", flush=True)
        sb = create_sandbox(base_image)
except RuntimeError as exc:
    print(f"[session] {exc}", file=sys.stderr, flush=True)
    sys.exit(1)


def print_process_output(process: modal.container_process.ContainerProcess) -> None:
    for line in process.stdout:
        # Avoid double newlines when streaming output.
        print(line, end="", flush=True)
    process.wait()
    if process.returncode != 0:
        raise RuntimeError(f"[sandbox] command exited with code {process.returncode}")


agent_started = False
try:
    if not restored:
        # Sync the target repo's git history into /app.
        target_sync_process = sb.exec(
            "bash",
            "-lc",
            (
                "set -euo pipefail; "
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

    agent_started = True
    if restored:
        print("[session] starting Pi from persisted filesystem session", flush=True)
    p = sb.exec(
        "node",
        "/opt/agent/dist/index.js",
        json.dumps(agent_payload),
        timeout=1800,
        stderr=modal.stream_type.StreamType.STDOUT,
    )
    print_process_output(p)
finally:
    if agent_started:
        try:
            snapshot = sb.snapshot_filesystem()
            snapshot_id = snapshot.object_id
            snapshot_store[session_id] = snapshot_id
            print(
                f"[session] saved snapshot {snapshot_id} for session {session_id}",
                flush=True,
            )
        except Exception as exc:
            print(f"[session] snapshot failed: {exc}", file=sys.stderr, flush=True)
    sb.terminate()
