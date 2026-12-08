# Sandbox

HTTP service that provisions isolated workspaces for flaky test remediation.

The service owns all Docker-specific logic. No other component imports this
package; callers integrate through the HTTP API below.

## Boundaries

- `sandbox_service.api` exposes the HTTP contract.
- `sandbox_service.infrastructure.docker_provider` is the local Docker adapter.
- Sandbox containers receive no Docker socket and no orchestrator filesystem.
- Each sandbox gets its own Docker volume and container.
- The Docker daemon is selected through `DOCKER_HOST`, so the same adapter works
  with a host Docker socket or with a Docker-in-Docker sidecar.

## HTTP API

### Create a sandbox

```http
POST /sandboxes
Content-Type: application/json

{
  "repo_url": "https://github.com/acme/repo.git",
  "commit_sha": "abc123",
  "job_id": 42
}
```

Returns `201 Created`:

```json
{
  "sandbox_id": "1a2b3c4d5e6f",
  "workspace": "/workspace"
}
```

The repository is cloned and checked out at `/workspace` before the request
returns.

### Execute a command

```http
POST /sandboxes/{sandbox_id}/exec
Content-Type: application/json

{
  "command": ["python", "-m", "pytest", "-q"],
  "cwd": "/workspace",
  "timeout_seconds": 600
}
```

Returns:

```json
{
  "exit_code": 1,
  "stdout": "...",
  "stderr": "..."
}
```

`cwd` defaults to `/workspace`. The timeout is implemented with `timeout(1)`;
an expired command exits with code `124`.

### Destroy a sandbox

```http
DELETE /sandboxes/{sandbox_id}
```

Returns `204 No Content`. Destroying a missing sandbox is idempotent.

### Health

```http
GET /health
```

## Local runtime

The sandbox service creates containers from `SANDBOX_RUNTIME_IMAGE`. The local
runtime image is built from `runtime/Dockerfile` and contains git, Python, pip,
and pytest. Extend that image when repositories need additional system
dependencies.

The root `docker-compose.yml` builds the runtime image and starts the sandbox
service with a restricted Docker socket proxy:

```bash
docker compose up --build
```

The proxy exposes only the Docker APIs needed for container, exec, image,
network, and volume management. The Docker socket is never mounted into a
sandbox.

For CI, replace the socket proxy with a Docker-in-Docker service and set:

```env
DOCKER_HOST=tcp://dind:2375
```

No adapter code changes are required.

## Running locally without Compose

Build the runtime image first:

```bash
docker build -t flaky-remediator/sandbox-runtime:local runtime
```

Then install and run the service from this directory:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e '.[test]'
SANDBOX_RUNTIME_IMAGE=flaky-remediator/sandbox-runtime:local \
  uvicorn sandbox_service.api:app --host 0.0.0.0 --port 8000
```

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `DOCKER_HOST` | Docker default | Docker daemon endpoint |
| `SANDBOX_RUNTIME_IMAGE` | `flaky-remediator/sandbox-runtime:local` | Image used for sandbox containers |
| `SANDBOX_EXEC_USER` | `1000:1000` | User for clone, checkout, and exec |
| `SANDBOX_WORKSPACE_PATH` | `/workspace` | Workspace mount inside the sandbox |
| `SANDBOX_MEMORY_LIMIT` | `2g` | Per-sandbox memory limit |
| `SANDBOX_NANO_CPUS` | `2000000000` | Per-sandbox CPU limit |
| `SANDBOX_PIDS_LIMIT` | `512` | Per-sandbox process limit |
