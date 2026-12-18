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
- The deterministic Python steps are run by `agent/scripts/run_flaky_agent.py` and the combined JSON is passed to the Node agent as part of its payload/context. No context-directory files are required.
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

Implemented in `agent/scripts/fetch_flaky_job_info.py` and invoked by the external Python launcher `agent/scripts/run_flaky_agent.py` before the Node/Pi agent starts.

- [x] Resolve job ID to run, repository, branch, SHA, and URL.
- [x] Fetch job logs and relevant artifacts.
- [x] Extract failed tests, error messages, complete untruncated failure tracebacks, and complete untruncated pytest command.
- [x] Return compact structured failures (messages + tracebacks) and command without truncating them.
- [x] Return a compact JSON payload injected into agent context; optionally write it with `--output` for debugging.
- [x] Run only once per session, avoiding repeated fetches.
- [x] Add tests with sample logs/JUnit XML.

### Pre-agent: prepare target repo — implemented

Implemented in `agent/scripts/prepare_target_repo.py` and run by the external Python launcher after `fetch_flaky_job_info.py`. It assumes the target image/workdir already contains the target repo checkout and commit locally, performs no network/GitHub access, checks out the passed-in SHA detached, and verifies `HEAD == job.sha`. Dependency-change checks are intentionally out of scope.

- [x] Require the target workdir to already be a git repository checkout.
- [x] Locally check out the passed-in job SHA with no fetch/network access.
- [x] Verify `HEAD` matches the job SHA and emit compact JSON.
- [x] Add test with a local git repository and stale/dirty pre-existing workdir files.

### Pre-agent: compact isolation scan — implemented

Implemented in `agent/scripts/run_flaky_agent.py` using `flaky_scan_isolation.scan_isolation()`. After workspace preparation, the launcher injects a compact `isolation_scan` summary into the agent context: files scanned, finding summary, and up to 10 shared-state groups (mutators, readers, affected-test count, suggested reset site). Full findings remain available through the `flaky_scan_isolation` tool.

- [x] Auto-run an isolation scan over the checked-out repo before agent inference.
- [x] Keep context small by including grouped summaries, not raw findings.
- [x] Surface shared-state groups and suggested reset/reset method upfront.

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

### `flaky_reproduce` — implemented tool

Implemented as a Pi tool in `agent/src/index.ts` backed by `agent/scripts/reproduce_flaky_test.py`. Reproduction is an agent tool (not a deterministic pre-agent step) because it is exploratory and flaky failures may need repeated/iterative runs.

- [x] Replay the failing pytest command from the preloaded job info.
- [x] Support `repeat` for repeated runs (1-50) with aggregated summary.
- [x] Support `seeds` for fixed pytest-randomly seeds and expose observed seeds in output.
- [x] Support deterministic `order`/`orders` strategies (`default`, `reverse`, `failed-first`, `failed-last`) with pytest-randomly disabled and expose order/test count.
- [x] Add a concise matrix mode: one call over multiple seeds and/or order modes returns a compact pass/fail `matrix` instead of separate invocations.
- [x] Support structured `node_ids` / `test_paths` / `command_prefix` explicit runner plus `command` override.
- [x] Degrade gracefully to default pytest when job command is invalid or truncated.
- [x] Support `include_output` for truncated failure output.
- [x] Return compact JSON by default.
- [x] Keep standalone CLI support via `reproduce_flaky_test.py`.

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

### `flaky_bisect` — implemented tool

Implemented as a Pi tool in `agent/src/index.ts` backed by `agent/scripts/bisect_flaky_test.py`. Scoped to a supplied known failing ordered batch (e.g. from a CI shard), not full-suite discovery.

- [x] Require an ordered `batch` of pytest node IDs from the known failing batch.
- [x] Run the supplied batch in order with pytest-randomly disabled.
- [x] Delta-debug/minimize the failing ordered batch to a toxic combination while preserving relative order.
- [x] Support target selection, evaluation budget, timeout, and reverse-order confirmation.
- [x] Add synthetic minimization and batch validation tests.

### `flaky_search` — implemented tool

Implemented as a Pi tool in `agent/src/index.ts` backed by `agent/scripts/flaky_code_search.py`.

- [x] Structured regex/fixed-string search with path and glob filters.
- [x] Optional context lines before/after matches.
- [x] Token-bounded output (max matches, max chars/line, approx output cap) with truncation marker.
- [x] Compact JSON with file/line/text references and files scanned count.
- [x] Add tests for globs, context lines, path filters, fixed strings, case-insensitivity, and limits.

### `flaky_scan_isolation` — implemented tool

Implemented as a Pi tool in `agent/src/index.ts` backed by `agent/scripts/flaky_scan_isolation.py`.

- [x] Scan for shared mutable/reassigned class state.
- [x] Scan for mutable module globals and global mutation functions.
- [x] Scan for fixtures that mutate shared state without yield/finally teardown.
- [x] Scan tests for calls to shared-state mutators/readers and direct shared-attribute access.
- [x] Return compact findings with file/line references and summary counts.
- [x] Group findings by shared-state symbol with mutators, readers, affected tests, and suggested reset/fixture site.
- [x] Auto-run a compact grouped summary as a deterministic pre-agent step; full scan remains a tool.
- [x] Add tests with sample Python test suites.

### Optional: `flaky job <job_id>` tool wrapper

- [ ] Expose job lookup as a tool only for fetching additional/unexpected job IDs.
- [ ] Do not rely on this tool for the primary job; the deterministic pre-agent step remains authoritative.
- [ ] Reuse the same core implementation and compact output.
