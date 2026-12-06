# Minimal Pi Agent (Pi SDK + Gemini + Docker Compose)

A minimal AI coding agent built with the **Pi SDK** ([@earendil-works/pi-coding-agent](https://docs.pi.dev/latest/sdk)), powered by **Google Gemini**, running containerized with **Docker Compose**.

## Features

- **Pi SDK Integration**: Uses `createAgentSession` and `ModelRuntime` from `@earendil-works/pi-coding-agent`.
- **Google Gemini Only**: Configured specifically for Gemini models (`gemini-3.8-flash` by default, or any other Gemini model).
- **Coding Tools Out of the Box**: Includes Pi's built-in tools (`read`, `bash`, `edit`, `write`) scoped to the workspace directory.
- **Docker Compose Setup**: Zero local Node.js setup required; isolated execution environment with git, bash, and standard tools.
- **HTTP API**: Runs the agent in the background via `POST /runs` and returns immediately.
- **Mounted Workspace**: Any files created or modified by the agent are saved to `./workspace` on the host machine.

---

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) & [Docker Compose](https://docs.docker.com/compose/)
- A Google Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey)

---

## Quick Start

### 1. Configure the API Key

Create a `.env` file from the provided example:

```bash
cp .env.example .env
```

Edit `.env` and set your `GEMINI_API_KEY`:

```env
GEMINI_API_KEY=your_actual_gemini_api_key_here
GEMINI_MODEL=gemini-3.8-flash
```

*(Optional: Set `WORKSPACE_PATH=/path/to/any/project` to point the agent to an existing project on your host.)*

### 2. Start the Container

```bash
docker compose up --build -d
```

### 3. Send a Run Request

```bash
curl -i -X POST http://localhost:3000/runs \
  -H 'Content-Type: application/json' \
  -d '{
    "run_id": "demo-run-1",
    "repository": "acme/repo",
    "commit": "abc123",
    "failures": [
      {
        "test": "tests/test_foo.py::test_bar",
        "message": "boom",
        "traceback": "Traceback (most recent call last): ..."
      }
    ]
  }'
```

The server responds immediately while the agent continues in the background:

```http
HTTP/1.1 202 Accepted
Content-Type: application/json; charset=utf-8

{"status":"accepted","run_id":"demo-run-1"}
```

---

## How to Use the HTTP Server

The Docker image starts the HTTP server by default on port `3000`.

### Run in Docker

Start the container:

```bash
docker compose up --build -d
```

Spin up the container, wait for health, and submit a payload in one command:

```bash
docker compose up --build -d && \
until curl -sf http://localhost:3000/health >/dev/null; do sleep 1; done && \
curl -i -X POST http://localhost:3000/runs \
  -H 'Content-Type: application/json' \
  -d '{"run_id":"demo-run-1","repository":"acme/repo","commit":"abc123","failures":[{"test":"tests/test_foo.py::test_bar","message":"boom","traceback":"..."}]}'
```

Check health:

```bash
curl http://localhost:3000/health
```

Follow server/agent logs:

```bash
docker compose logs -f agent
```

The run is accepted before the agent finishes. Background run progress and errors are written to the container logs.

Stop the container:

```bash
docker compose down
```

### Run Locally (Without Docker)

```bash
npm run dev:server
# or after building:
npm run build && npm run start:server
```

The server listens on `PORT` (default `3000`) and exposes:

- `POST /runs` (also `POST /`) — accepts a `FlakyRemediatorPayload`, starts `runAgent` in the background, and immediately returns `202 Accepted`.
- `GET /health` — returns `{ "status": "ok" }`.

Example:

```bash
curl -X POST http://localhost:3000/runs \
  -H 'content-type: application/json' \
  -d '{
    "run_id": "run-123",
    "repository": "acme/repo",
    "commit": "abc123",
    "failures": [
      { "test": "tests/test_foo.py::test_bar", "message": "boom", "traceback": "..." }
    ]
  }'
```

Response:

```json
{ "status": "accepted", "run_id": "run-123" }
```

The request returns before the agent finishes. Background run progress and errors are written to the server's stdout/stderr.

---

## Working with Files (Workspace Mount)

By default, the `./workspace` directory in this repository is mounted to `/workspace` inside the container:

- Files placed in `./workspace` on your host are immediately visible to the agent.
- Files edited or created by the agent are immediately written back to `./workspace` on your host.

To point the agent to a different directory on your machine without copying files:

```bash
WORKSPACE_PATH=/path/to/your/repo docker compose up -d
```

---

## Local Development (Without Docker)

You can also run the agent directly on your host machine if you have Node.js 22+:

1. Install dependencies:
   ```bash
   npm install
   ```

2. Build the TypeScript code:
   ```bash
   npm run build
   ```

3. Run the HTTP server with your API key:
   ```bash
   GEMINI_API_KEY="your-key" npm run dev:server
   ```

---

## Project Structure

```text
├── Dockerfile              # Multi-stage Docker build (Node 22 + bash, git, curl)
├── docker-compose.yml      # Service configuration and volume mounts
├── package.json            # Project dependencies (@earendil-works/pi-coding-agent)
├── tsconfig.json           # TypeScript configuration (ES2022/NodeNext)
├── src/
│   ├── index.ts            # Pi SDK agent session lifecycle and runAgent()
│   ├── server.ts           # Minimal Node HTTP endpoint for background agent runs
│   └── settings.ts         # SettingsManager configuration (Gemini overrides)
├── workspace/              # Default host directory mounted to container /workspace
├── .env.example            # Environment variables template
└── README.md
```
