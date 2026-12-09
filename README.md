# Flaky Test Remediator (MVP)

A lightweight, provider-agnostic flaky test remediator powered by **FastAPI**, **Docker sandboxes**, and **Pi Agent** (`@earendil-works/pi-coding-agent`).

## How It Works

1. **Trigger (`POST /remediate`):** FastAPI authenticates the request, deduplicates active runs, and queues a background task (`202 Accepted`).
2. **Deterministic Hydration (`app/infrastructure/github.py`):** Fetches the failed workflow run's commit SHA, branch, and zipped logs from the GitHub API, strips ANSI codes, and extracts the failure trace.
3. **Credential-Safe Pre-Clone (`app/infrastructure/git_client.py`):** Clones the repository on the host into `/tmp/jobs/<id>/repo`, checks out the failing commit, and removes the git remote so `GITHUB_TOKEN` never enters the container.
4. **Isolated Sandbox Execution (`app/infrastructure/sandbox.py`):** Launches an ephemeral Docker container (`flaky-sandbox:mvp`) with the workspace mounted at `/workspace` and passes only your configured LLM provider credentials. Pi Agent reproduces, fixes, and verifies the test locally.
5. **Draft PR Creation:** On the host, if Pi Agent modified any files, the worker commits the patch to a new branch, pushes it, opens a Draft Pull Request on GitHub, and deletes the temporary workspace.

---

## Project Structure

The code is organized around one use case with dependencies injected manually in `bootstrap.py`:

```
app/
  application/
    models.py          # FailureContext
    ports.py           # Abstract dependencies used by the use case
    use_cases.py       # RemediateFlakyTest orchestration
  infrastructure/
    github.py          # GitHub API, log hydration, change request creation
    git_client.py      # CLI git checkout, commit, push
    sandbox.py         # PiDockerSandbox execution
    workspace.py       # Job directory lifecycle
  presentation/
    routes.py          # FastAPI routes and bearer auth
  bootstrap.py         # Composition root / manual dependency injection
main.py                # app = create_app()
```

---

## Prerequisites

- **Python 3.12+** (and `uv` or `pip`)
- **Docker** daemon running locally (the current user must have permission to access `/var/run/docker.sock`)
- **Git** installed on the host
- A **GitHub Personal Access Token** (`GITHUB_TOKEN`) with `actions:read`, `contents:write`, and `pull_requests:write` permissions. If `GITHUB_TOKEN` is read-only, set `GIT_PUSH_TOKEN` to a token with `contents:write`; the worker also falls back to an authenticated `gh` CLI token when available.
- An **LLM API Key** from any provider supported by Pi Agent (e.g., OpenAI, Google Gemini, OpenRouter, Mistral, Groq, etc.)

---

## Running Locally

### 1. Build the Sandbox Image

Build the Docker image that contains Node.js, Python, and Pi Agent:

```bash
docker build -f Dockerfile.sandbox -t flaky-sandbox:mvp .
```

*(If your target repositories use Go, Rust, or Java, add those toolchains to `Dockerfile.sandbox` before building.)*

### 2. Install Host Dependencies

Using `uv`:

```bash
uv venv
source .venv/bin/activate
uv pip install -e .
```

Or using standard `pip`:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install fastapi uvicorn docker httpx
```

### 3. Configure Environment Variables

Copy `.env.example` and export the variables in your shell:

```bash
cp .env.example .env
```

Example for **OpenAI**:

```bash
export GITHUB_TOKEN="ghp_..."
export REMEDIATOR_SECRET="my-local-secret"
export LLM_API_KEY="sk-..."
export LLM_API_KEY_ENV="OPENAI_API_KEY"
export PI_MODEL_ARGS="--provider openai --model gpt-4o"
```

Example for **Google Gemini**:

```bash
export GITHUB_TOKEN="ghp_..."
export REMEDIATOR_SECRET="my-local-secret"
export LLM_API_KEY="AIza..."
export LLM_API_KEY_ENV="GEMINI_API_KEY"
export PI_MODEL_ARGS="--provider google --model gemini-2.5-pro"
```

Example for **OpenRouter**:

```bash
export GITHUB_TOKEN="ghp_..."
export REMEDIATOR_SECRET="my-local-secret"
export LLM_API_KEY="sk-or-..."
export LLM_API_KEY_ENV="OPENROUTER_API_KEY"
export PI_MODEL_ARGS="--provider openrouter --model anthropic/claude-sonnet-4"
```

Example for **OpenCode Go**:

```bash
export GITHUB_TOKEN="ghp_..."
export REMEDIATOR_SECRET="my-local-secret"
export LLM_API_KEY="sk-..."
export LLM_API_KEY_ENV="OPENCODE_API_KEY"
export PI_MODEL_ARGS="--provider opencode-go --model kimi-k3"
```

### 4. Start the FastAPI Server

```bash
uvicorn main:app --host 0.0.0.0 --port 8000
```

Verify the server is up:

```bash
curl http://localhost:8000/health
```

### 5. Trigger a Test Remediation

Send a `POST` request with a real failed GitHub Actions `run_id` from a repository your `GITHUB_TOKEN` can access:

```bash
curl -X POST http://localhost:8000/remediate \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer my-local-secret" \
  -d '{"repo": "your-org/your-repo", "run_id": 123456789}'
```

Watch the `uvicorn` terminal logs to follow hydration, sandbox execution, and Draft PR creation.

---

## Connecting to GitHub Actions

An example workflow step is included in `.github/workflows/ci-example.yml`. Add `REMEDIATOR_URL` and `REMEDIATOR_SECRET` to your repository's GitHub Actions secrets so failed CI runs trigger your server automatically.
