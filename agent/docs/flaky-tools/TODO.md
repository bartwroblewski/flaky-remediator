# Flaky Tools Implementation Todo

Scope: implement the suggested `flaky` tool set only. Do not implement prompt/task-contract changes, workdir layout changes, or other non-tool recommendations yet.

Recommended split:

- **Deterministic steps** run automatically in the runner/orchestrator before or after the agent. The model does not decide whether to call them.
- **Agent tools** are exposed to the agent for investigation and iteration.
- Overlapping tools (e.g. `reproduce`, `verify`) should share one core implementation used by both the deterministic runner steps and the agent tool wrappers.

All commands/tools should return compact, structured JSON by default, support nonzero exit codes on failure, and avoid dumping full logs/code unless explicitly requested.

### Environment assumptions

- `GH_TOKEN` is assumed to be present in the environment (for example via `sandbox/.env` / Modal Secret). The deterministic job step reads it directly.
- `FLAKY_JOB_ID` identifies the primary GitHub Actions job for the deterministic pre-agent step.
- `GITHUB_REPOSITORY` may provide `OWNER/REPO`; otherwise the script falls back to `FLAKY_REPO` or the git `origin` remote.
- `FLAKY_CONTEXT_DIR` optionally overrides the context artifact directory (default: `/tmp/flaky-context`).

## Shared foundations

- [ ] Pick the CLI entrypoint/package layout for the `flaky` command.
- [ ] Define shared JSON output and error formatting.
- [ ] Add compact artifact/metadata caching under a predictable local/session directory.
- [ ] Add shared GitHub API helpers for job/run/repo/PR data.
- [ ] Add pytest log/JUnit XML parsers for failed-test extraction, command parsing, and seeds.
- [ ] Install/configure `gh` CLI or GitHub MCP support for tool workflows.
- [ ] Configure git credential helper so fetch/push/PR operations work without tokenized URLs.
- [ ] Add basic tests for shared helpers.

## Deterministic runner steps

These should be wired into the runner/orchestrator explicitly.

### Pre-agent: `flaky job <job_id>` — implemented

Implemented in `agent/scripts/flaky_job.py`, hooked into the Pi `before_agent_start` lifecycle via an inline extension in `agent/src/index.ts`, and activated when `FLAKY_JOB_ID` is set.

- [x] Resolve job ID to run, repository, branch, SHA, and URL.
- [x] Fetch job logs and relevant artifacts.
- [x] Extract failed tests, error messages, tracebacks, pytest command, and random seed.
- [x] Return only the relevant failure blocks, not the full log.
- [x] Write compact context artifacts for the agent/session, e.g. `job.json`, `failures.json`, `job.log.trimmed`.
- [x] Cache job metadata/artifacts for reuse within the session.
- [x] Add tests with sample logs/JUnit XML.

### Pre-agent baseline (optional): initial `flaky reproduce <job_id>`

- [ ] Replay the exact failing command and seed locally using a shared core implementation.
- [ ] Record pass/fail summary and first failing seed as baseline context.
- [ ] Add tests for pass, fail, and missing-command cases.

### Post-agent: final `flaky verify`

- [ ] Run deterministic forward order.
- [ ] Run deterministic reverse order.
- [ ] Run fixed seed list.
- [ ] Support optional `--repeat N`.
- [ ] Parse JUnit XML into a compact summary.
- [ ] Fail with nonzero exit code if verification fails.
- [ ] Block PR creation if final verification fails.
- [ ] Add tests for summary parsing and failure behavior.

### Post-agent: `flaky pr ensure`

- [ ] Auto-configure GitHub auth for git/API operations.
- [ ] Derive base branch from job metadata when available.
- [ ] Detect existing PR/branch for the same job ID to avoid duplicates.
- [ ] Idempotently create or update branch, commit, push, and PR.
- [ ] Return PR URL and changed-file summary.
- [ ] Add tests for duplicate detection and idempotency where practical.

## Agent tools

Expose these to the agent for decisions/iteration during the task.

### `flaky reproduce <job_id>`

- [ ] Replay the exact failing command/seed locally.
- [ ] Run forward and reverse deterministic orders.
- [ ] Run a fixed seed matrix.
- [ ] Return pass/fail summary and first failing seed.
- [ ] Keep full pytest output behind an explicit verbose flag.
- [ ] Reuse the same core implementation as the deterministic baseline step.

### `flaky verify`

- [ ] Forward-order verification.
- [ ] Reverse-order verification.
- [ ] Fixed seed list verification.
- [ ] Optional `--repeat N`.
- [ ] Compact JUnit XML summary.
- [ ] Reuse the same core implementation as the deterministic final verification step.

### `flaky history <test>`

- [ ] Query recent runs/artifacts for the target test.
- [ ] Build compact pass/fail history.
- [ ] Compute a flakiness score over the history window.
- [ ] Cache lookups within the session.
- [ ] Add tests for history aggregation and score calculation.

### `flaky bisect`

- [ ] Implement binary-search/minimization over failing test subsets.
- [ ] Support order-dependent failures.
- [ ] Support seed-dependent failures.
- [ ] Return minimized reproducer and pass/fail summary.
- [ ] Add tests with synthetic minimization cases.

### `flaky scan-isolation`

- [ ] Scan for shared mutable class state.
- [ ] Scan for module globals.
- [ ] Scan for unreset fixtures.
- [ ] Scan for order-dependent side effects.
- [ ] Return compact findings with file/line references.
- [ ] Add tests with sample Python test suites.

### Optional: `flaky job <job_id>` tool wrapper

- [ ] Expose job lookup as a tool only for fetching additional/unexpected job IDs.
- [ ] Do not rely on this tool for the primary job; the deterministic pre-agent step remains authoritative.
- [ ] Reuse the same core implementation and compact output.
