# Minimal Pi Agent (Pi SDK + Gemini + Docker Compose)

A minimal AI coding agent built with the **Pi SDK** ([@earendil-works/pi-coding-agent](https://docs.pi.dev/latest/sdk)), powered by **Google Gemini**, running containerized with **Docker Compose**.

## Features

- **Pi SDK Integration**: Uses `createAgentSession` and `ModelRuntime` from `@earendil-works/pi-coding-agent`.
- **Google Gemini Only**: Configured specifically for Gemini models (`gemini-3.8-flash` by default, or any other Gemini model).
- **Coding Tools Out of the Box**: Includes Pi's built-in tools (`read`, `bash`, `edit`, `write`) scoped to the workspace directory.
- **Docker Compose Setup**: Zero local Node.js setup required; isolated execution environment with git, bash, and standard tools.
- **Interactive REPL & Single-Shot Modes**: Run an interactive multi-turn session or pass prompts directly as CLI arguments.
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

### 2. Build the Container

```bash
docker compose build
```

---

## How to Use the Agent

### Mode A: Interactive REPL (Multi-Turn Chat)

Launch an interactive session where you can chat and give the agent multiple tasks in sequence:

```bash
docker compose run --rm agent
```

Example session:
```text
=== Pi Agent (Gemini) ===
Model:     google/gemini-3.8-flash
Workspace: /workspace
Tools:     read, bash, edit, write
Type your prompt and press Enter. Type 'exit' or 'quit' to end the session.

pi> List all files in the workspace
pi> Create a Python script that calculates primes up to 100
pi> Run the test suite using pytest
pi> exit
```

### Mode B: Single Prompt (Non-Interactive)

Pass your prompt directly as arguments to `docker compose run`:

```bash
docker compose run --rm agent "What files are in this workspace?"
```

```bash
docker compose run --rm agent "Create a simple Node.js HTTP server in server.js"
```

The agent will execute the task, use any necessary tools (`read`, `bash`, `edit`, `write`), output the result, and exit.

---

## Working with Files (Workspace Mount)

By default, the `./workspace` directory in this repository is mounted to `/workspace` inside the container:

- Files placed in `./workspace` on your host are immediately visible to the agent.
- Files edited or created by the agent are immediately written back to `./workspace` on your host.

To point the agent to a different directory on your machine without copying files:

```bash
WORKSPACE_PATH=/path/to/your/repo docker compose run --rm agent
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

3. Run with your API key:
   ```bash
   GEMINI_API_KEY="your-key" npm start
   # or with a single prompt:
   GEMINI_API_KEY="your-key" npm start "List all files in current folder"
   ```

---

## Project Structure

```text
├── Dockerfile              # Multi-stage Docker build (Node 22 + bash, git, curl)
├── docker-compose.yml      # Service configuration and volume mounts
├── package.json            # Project dependencies (@earendil-works/pi-coding-agent)
├── tsconfig.json           # TypeScript configuration (ES2022/NodeNext)
├── src/
│   ├── index.ts            # Pi SDK agent session lifecycle & REPL prompt loop
│   └── settings.ts         # SettingsManager configuration (Gemini overrides)
├── workspace/              # Default host directory mounted to container /workspace
├── .env.example            # Environment variables template
└── README.md
```
