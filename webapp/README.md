# Sandbox Web App

Minimal FastAPI + vanilla JS UI for launching `sandbox/create_sandbox.py` with a prompt and continuing sessions through Modal filesystem snapshots.

## Run

```bash
cd webapp
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Open http://localhost:8000.

## How it works

- `POST /api/runs` starts `sandbox/create_sandbox.py --session-id <id> --prompt <prompt>` in a background thread.
- `GET /api/runs/{run_id}` returns status and accumulated output; the frontend polls it.
- Reusing the same session ID restores the snapshot and continues the Pi session in a new sandbox.
- Leave session ID blank to start a new session.

## Environment overrides

- `SANDBOX_PYTHON`: Python used to run `create_sandbox.py` (defaults to `sandbox/venv/bin/python` if present).
- `SANDBOX_CREATE_SCRIPT`: path to `create_sandbox.py`.
- `SANDBOX_CWD`: working directory for the script (default `sandbox/`).
- `SANDBOX_REPOS`: comma-separated list of selectable repos (default `bartwroblewski/flaky-bench`).
- `MODAL_WEBAPP_DICT`: Modal Dict used for session/run metadata (defaults to the snapshot Dict).
- `MODAL_WEBAPP_PROMPT_QUEUE`: per-session prompt Queue (default `flaky-remediator-session-prompts`).
- `MODAL_WEBAPP_DISPATCH_QUEUE`: session dispatch Queue (default `flaky-remediator-session-dispatch`).
- `WEBAPP_MAX_WORKERS`: concurrent session workers (default `4`).

Requires Modal credentials configured for the sandbox Python environment and `sandbox/.env` for secrets.
