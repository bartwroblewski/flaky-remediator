## Pi session analysis & recommendations for a flaky-test remediation specialist

### What this session actually spent effort/tokens on

1. **Broad repo discovery** — parallel `ls`, `cat README/TODO/source`, `find tests .github`, `git log/status/remote`, and env filtering. Useful, but much of it could be pre-summarized by a repo manifest.
2. **Repeated GitHub API plumbing** — `curl` + inline Python to fetch job metadata, logs, artifacts, branches, PRs, PR diffs, and authenticated user. Several calls were independent and could have been one tool invocation.
3. **Verbose CI data** — downloaded the full ~23 KB job log and tailed 100 lines. Only the pytest seed, command, failure block, and JUnit XML mattered.
4. **Historical PR inspection** — checked existing PRs/branches because 8 prior PRs already existed. This was useful for deduplication, but expensive in ad-hoc form.
5. **Ad-hoc verification** — shell loop over 8 seeds plus explicit forward/reverse test order. Correct, but not standardized.
6. **Preventable failures** — two malformed inline Python snippets and one failed `git fetch` because git had no auth configured. A wrapper CLI would eliminate these retry cycles.
7. **Docker vs local** — job ran tests in Docker compose, but local pytest reproduced the issue in ~0.01s. Local-first repro plus optional container parity check is much faster.

### Concrete tools to add

A small repo-aware CLI or MCP tool set, all returning compact JSON:

- `flaky job <job_id>`
  - Resolves job → run → repo/branch/SHA/URL.
  - Extracts failed tests, messages, tracebacks, pytest command, and random seed from logs/JUnit XML.
  - Returns only the relevant failure block, not the full log.
- `flaky reproduce <job_id>`
  - Replays the exact command/seed locally.
  - Runs both deterministic orders and a fixed seed matrix.
  - Returns pass/fail summary and first failing seed, not full pytest output unless asked.
- `flaky verify`
  - Standard deterministic verification: forward order, reverse order, fixed seed list, optional `--repeat N`.
  - Parses JUnit XML into a compact summary.
- `flaky pr ensure`
  - Idempotently creates/updates branch, commit, push, and PR.
  - Auto-configures GitHub auth, derives base branch from job metadata, detects existing PR for the same job ID to avoid duplicates.
- `flaky history <test>`
  - Queries recent runs/artifacts and builds a pass/fail flip history with flakiness score.
- `flaky bisect`
  - Minimizes failing test subsets/orderings/seeds using binary search.
- `flaky scan-isolation`
  - AST/grep-style scan for shared mutable class state, module globals, unreset fixtures, and order-dependent side effects.

Also install/configure **`gh`** CLI or a GitHub MCP server and a git credential helper so `fetch`, `push`, and PR operations work without tokenized URLs or retries.

### Prompt / task-contract improvements

A dedicated system prompt for the flaky-test agent should include:

- **Input contract**: job ID, repository, expected base branch, and whether to open/update a PR.
- **Workflow contract**:
  1. Fetch and summarize failed job.
  2. Reproduce locally using the recorded seed/order.
  3. Fix the minimal root cause, preferring test isolation over production-semantic changes.
  4. Run deterministic verification matrix.
  5. Open/update PR with job link, root cause, fix, and verification.
- **Guardrails**:
  - Keep diffs minimal; don't update README/TODO unless required.
  - Don't create a duplicate PR for the same job ID.
  - Don't dump full logs, full JSON responses, or repeated file contents into context.
  - Prefer structured scripts over exploratory shell/Python one-liners.
- **Output contract**: PR URL, changed files, verification results, and any known limitations.

### Workdir / context layout

Pre-populate an artifact directory so the agent does not have to rediscover context:

```text
/workspace/repo/                 # checkout at failed job SHA or fix branch
/workspace/context/
  job.json                       # job/run/branch/SHA/URL
  failures.json                  # parsed JUnit failures
  report.xml                     # downloaded artifact
  job.log.trimmed                # failure section only
  test-history.json              # recent pass/fail flips
  agent-plan.md                  # current plan/state
```

Pre-install dependencies and warm the test environment. Use the local environment for fast reproduction; run Docker/compose only for final CI-parity validation.

### Determinism and speed gains

- Use a **fixed seed list and explicit forward/reverse orders** rather than exploratory loops.
- Pin the Python/pytest environment or reuse the container image so local results match CI.
- Return command outputs as structured summaries with nonzero exit codes.
- Batch independent GitHub lookups into one tool call.
- Cache job metadata/artifacts locally within the session.
- Avoid re-reading remote PR/branch lists unless checking for duplicate work.

For this specific repo, a minimal custom `flaky` CLI would likely reduce the session to roughly: fetch job summary → reproduce failing seed → add/verify fixture → open PR, with far fewer API round-trips and retries.
