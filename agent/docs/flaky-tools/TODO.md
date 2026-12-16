# Flaky Tools Implementation Todo

Scope: implement the suggested `flaky` tool set only. Do not implement prompt/task-contract changes, workdir layout changes, or other non-tool recommendations yet.

Recommended split:

- **Deterministic steps** run automatically in the runner/orchestrator before or after the agent. The model does not decide whether to call them.
- **Agent tools** are exposed to the agent for investigation and iteration.
- Overlapping tools (e.g. `reproduce`, `verify`) should share one core implementation used by both the deterministic runner steps and the agent tool wrappers.

All commands/tools should return compact, structured JSON by default, support nonzero exit codes on failure, and avoid dumping full logs/code unless explicitly requested.

### Environment and contract assumptions

- `GH_TOKEN` is assumed to be present in the environment (for example via `sandbox/.env` / Modal Secret). The deterministic job step reads it directly.
- The agent receives a JSON payload with `job_id` and optional `repo`: `{"job_id":"140171144437","repo":"OWNER/REPO"}`. The prompt is hardcoded as the flaky-remediator system prompt.
- The job ID is passed as a command-line argument to the Python deterministic step; it is not read from an environment variable.
- The Python step prints compact JSON directly and injects it into the agent context. No context-directory files are required; `--pretty` and `--output PATH` are available for standalone debugging.
- For standalone execution, `--repo` overrides repository detection; otherwise `GITHUB_REPOSITORY` or the git `origin` remote is used.

## Shared foundations

- [ ] Pick the CLI entrypoint/package layout for the `flaky` command.
- [ ] Define shared JSON output and error formatting.
- [ ] Add compact artifact/metadata caching under a predictable local/session directory.
- [ ] Add shared GitHub API helpers for job/run/repo/PR data.
- [ ] Add pytest log/JUnit XML parsers for failed-test extraction and command parsing.
- [ ] Install/configure `gh` CLI or GitHub MCP support for tool workflows.
- [ ] Configure git credential helper so fetch/push/PR operations work without tokenized URLs.
- [ ] Add basic tests for shared helpers.

## Deterministic runner steps

These should be wired into the runner/orchestrator explicitly.

### Pre-agent: fetch flaky job info — implemented

Implemented in `agent/scripts/fetch_flaky_job_info.py`, hooked into the Pi `before_agent_start` lifecycle via an inline extension in `agent/src/index.ts`, and driven by the agent's JSON payload (`job_id`, optional `repo`).

- [x] Resolve job ID to run, repository, branch, SHA, and URL.
- [x] Fetch job logs and relevant artifacts.
- [x] Extract failed tests, error messages, tracebacks, and pytest command.
- [x] Return only the relevant failure blocks, not the full log.
- [x] Return a compact JSON payload injected into agent context; optionally write it with `--output` for debugging.
- [x] Run only once per session, avoiding repeated fetches.
- [x] Add tests with sample logs/JUnit XML.

### Pre-agent: prepare target repo — implemented

Implemented in `agent/scripts/prepare_target_repo.py` and run by the Pi `before_agent_start` extension after `fetch_flaky_job_info.py` and before reproduction. It assumes the target image/workdir already contains the target repo checkout and commit locally, performs no network/GitHub access, checks out the passed-in SHA detached, and verifies `HEAD == job.sha`. Dependency-change checks are intentionally out of scope.

- [x] Require the target workdir to already be a git repository checkout.
- [x] Locally check out the passed-in job SHA with no fetch/network access.
- [x] Verify `HEAD` matches the job SHA and emit compact JSON.
- [x] Add test with a local git repository and stale/dirty pre-existing workdir files.

### Pre-agent baseline: reproduction — implemented

Implemented in `agent/scripts/reproduce_flaky_test.py` and run by the Pi `before_agent_start` extension after `fetch_flaky_job_info.py`. It consumes the fetched job JSON and returns compact baseline reproduction JSON.

- [x] Replay the exact failing pytest command locally using a shared core implementation (no SHA/branch handling; workspace checkout is a separate step).
- [x] Record compact pass/fail summary as baseline context.
- [x] Add tests for pass, fail, and missing-command cases.
- [x] Keep bisect as a separate agent tool/exploratory step; baseline reproduction only answers whether the recorded command reproduces locally.

### Post-agent: final `flaky verify`

- [ ] Run deterministic forward order.
- [ ] Run deterministic reverse order.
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

- [ ] Replay the exact failing command locally.
- [ ] Run forward and reverse deterministic orders.
- [ ] Return compact pass/fail summary.
- [ ] Keep full pytest output behind an explicit verbose flag.
- [ ] Reuse the same core implementation as the deterministic baseline step.

### `flaky verify`

- [ ] Forward-order verification.
- [ ] Reverse-order verification.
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
