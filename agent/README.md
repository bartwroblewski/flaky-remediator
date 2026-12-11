# Flaky Remediator Agent

A flaky-test remediation agent built with the [Pi SDK](https://docs.pi.dev/latest/sdk) (`@earendil-works/pi-coding-agent`).

## Features

- Pi SDK `createAgentSession` integration.
- Provider and model selected through `.env`.
- No agent tools enabled.
- No extensions loaded.
- Runs in Docker.

## Setup

```bash
cp .env.example .env
```

Set `API_KEY` and `LLM_MODEL` in `.env`.

## Run In Docker

Run these commands from the `agent/` directory.

Build the image:

```bash
docker build -t flaky-remediator-agent .
```

Run the agent with a prompt:

```bash
docker run --rm \
  --env-file .env \
  flaky-remediator-agent "Explain this repository."
```

To run the agent against a project, mount it at `/project`:

```bash
docker run --rm \
  --env-file .env \
  -v "/path/to/your/project:/project" \
  flaky-remediator-agent "Explain this repository."
```

The container starts in `/project`.

## Project Structure

```text
src/
  index.ts      # Pi SDK session, prompt execution, CLI entrypoint
  settings.ts   # Environment-only credentials and model selection
```
