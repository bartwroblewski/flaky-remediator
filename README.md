# Minimal Pi Agent (Pi SDK + Docker Compose)

A minimal AI coding agent built with the **Pi SDK** ([@earendil-works/pi-coding-agent](https://docs.pi.dev/latest/sdk)), running containerized with **Docker Compose**.

## Features

- **Pi SDK Integration**: Uses `createAgentSession` and `ModelRuntime` from `@earendil-works/pi-coding-agent`.
- **Provider Agnostic**: `API_KEY` and `LLM_MODEL` from `.env` are applied to the selected model provider; stored Pi credentials and settings files are ignored.
- **Coding Tools Out of the Box**: Includes Pi's built-in tools (`read`, `bash`, `edit`, `write`) scoped to the workspace directory.
- **Docker Compose Setup**: Zero local Node.js setup required; isolated execution environment with git, bash, and standard tools.
- **Express + Zod**: Runs the agent in the background via `POST /runs` and validates payloads with a declarative Zod schema.
- **OpenTelemetry + Jaeger**: Uses the [`pi-otel`](https://www.npmjs.com/package/pi-otel) extension to trace the agent lifecycle and export spans to Jaeger.
- **Mounted Workspace**: Any files created or modified by the agent are saved to `./workspace` on the host machine.

---

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) & [Docker Compose](https://docs.docker.com/compose/)
- An API key for at least one supported model provider

---

## Quick Start

### 1. Configure the API Key

Create a `.env` file from the provided example:

```bash
cp .env.example .env
```

Edit `.env` and set the API key and model to use:

```env
API_KEY=your_actual_api_key_here
LLM_MODEL=provider/model-id
```

`.env` is the only source for API keys and model selection. Stored Pi credentials (`auth.json`), `models.json`, and Pi settings files are not used.

*(Optional: Set `WORKSPACE_PATH=/path/to/any/project` to point the agent to an existing project on your host.)*

### 2. Start the Services

This starts both the agent HTTP server and Jaeger:

```bash
docker compose up --build -d
```

- Agent API: `http://localhost:3000`
- Jaeger UI: `http://localhost:16686`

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

{
  "status": "accepted",
  "run_id": "demo-run-1"
}
```

### 4. Inspect Traces

Open Jaeger and search for the `flaky-remediator` service:

```text
http://localhost:16686
```

Each accepted request creates one `pi.interaction` trace once the background agent starts.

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

Open the Jaeger UI:

```text
http://localhost:16686
```

In Jaeger, select the `flaky-remediator` service and search for traces. Only the agent lifecycle is instrumented by `pi-otel`; HTTP API requests are not traced. The main span is `pi.interaction`; child spans include:

- `pi.turn`
- `pi.llm_request` with token usage, cost, finish reason, model, and GenAI attributes
- `pi.tool.<name>` for tool calls and responses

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

- `POST /runs` (also `POST /`) — accepts a `FlakyRemediatorPayload`, starts `runAgent` in the background, and immediately returns `202 Accepted` with `run_id`.
- `GET /health` — returns `{ "status": "ok" }`.

Run progress and errors are written to server logs. Use Jaeger for tracing.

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
{
  "status": "accepted",
  "run_id": "run-123"
}
```

The request returns before the agent finishes. Background run progress and errors are written to the server's stdout/stderr.

---

## OpenTelemetry and Jaeger

Agent tracing is provided by the `pi-otel` Pi extension. It is loaded programmatically through `DefaultResourceLoader.extensionFactories` in `runAgent()`; there is no custom OpenTelemetry SDK or manual span creation in this project. The HTTP server and API requests are not instrumented.

Docker Compose runs Jaeger as a separate service and configures `pi-otel` with:

```env
OTEL_SERVICE_NAME=flaky-remediator
OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
```

Jaeger ports:

- `16686` — web UI
- `4317` — OTLP gRPC receiver
- `4318` — OTLP HTTP receiver

Trace structure:

- `pi.interaction` — one root span per prompt
- `pi.turn` — each agent turn
- `pi.llm_request` — model requests with GenAI token, cost, model, and finish-reason attributes
- `pi.tool.<name>` — tool calls and responses

`pi-otel` supports optional metrics and logs. For an OTLP backend that supports them, enable them with:

```env
PI_OTEL_METRICS=1
PI_OTEL_LOGS=1
```

Jaeger only stores traces, so leave these disabled for the default Compose setup.

For local development without Docker, set the exporter endpoint manually:

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 npm run dev:server
```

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

3. Run the HTTP server. `.env` is loaded automatically:
   ```bash
   npm run dev:server
   ```

---

## Project Structure

```text
├── Dockerfile              # Multi-stage Docker build (Node 22 + bash, git, curl)
├── docker-compose.yml      # Service configuration and volume mounts
├── package.json            # Project dependencies (Pi SDK + pi-otel + Express + Zod)
├── tsconfig.json           # TypeScript configuration (ES2022/NodeNext)
├── src/
│   ├── index.ts            # Pi SDK run lifecycle, pi-otel extension, and prompt
│   ├── server.ts           # Express HTTP endpoint and background execution
│   ├── validation.ts       # Declarative Zod request schema and middleware
│   └── settings.ts         # Standard Pi settings discovery
├── workspace/              # Default host directory mounted to container /workspace
├── .env.example            # Environment variables template
└── README.md
```
