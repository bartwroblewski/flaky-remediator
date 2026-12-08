# Flaky Remediator

Monorepo for the flaky test remediation system.

## Layout

```text
.
├── agent/        # Pi SDK agent and HTTP API (current implementation)
├── mcp/          # MCP server integrations
├── sandbox/      # Isolated test/remediation execution environment
└── orchestrator/ # Workflow orchestration across the components
```

## Agent

See [`agent/README.md`](agent/README.md) for setup, local development, Docker Compose usage, and the HTTP API.
