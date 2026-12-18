import {
  createAgentSession,
  DefaultResourceLoader,
  getAgentDir,
  SessionManager,
} from "@earendil-works/pi-coding-agent";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { spawnSync } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Type } from "typebox";
import { createAgentEnvironment } from "./settings.js";

export interface AgentPayload {
  job_id: string | number;
  repo?: string;
  context?: unknown;
}

export interface RunAgentOptions {
  cwd?: string;
  payload?: AgentPayload;
}

const FLAKY_REMEDIATOR_SYSTEM_PROMPT = `You are flaky-remediator, an autonomous specialist agent for diagnosing and fixing flaky tests.

You work inside the target repository in the current working directory. Use the preloaded GitHub job context and isolation scan summary to understand the failed job, identify the minimal root cause, apply a focused fix, and verify it. Check shared-state isolation findings early; use the flaky_scan_isolation tool if you need full findings. Prefer test isolation and minimal diffs over broad refactors. Do not invent job metadata; rely on the provided context and the repository itself.`;

const FLAKY_REMEDIATOR_TASK_PROMPT =
  "Investigate and fix the flaky test failure described in the preloaded GitHub job context. At the end analyze your seesion and tell we what more tools should i give you so there are less generic bash tool calls (for example, I already gave you reproduction tool - does this help reduce time and cost? But also challenge the idea, maybe bash is enough?";

const FLAKY_REPRODUCE_SCRIPT_PATH = fileURLToPath(
  new URL("../scripts/reproduce_flaky_test.py", import.meta.url)
);
const FLAKY_BISECT_SCRIPT_PATH = fileURLToPath(
  new URL("../scripts/bisect_flaky_test.py", import.meta.url)
);
const FLAKY_SCAN_ISOLATION_SCRIPT_PATH = fileURLToPath(
  new URL("../scripts/flaky_scan_isolation.py", import.meta.url)
);
const FLAKY_CODE_SEARCH_SCRIPT_PATH = fileURLToPath(
  new URL("../scripts/flaky_code_search.py", import.meta.url)
);

function getPreloadedJobInfo(payload: AgentPayload): Record<string, unknown> | null {
  const context = payload.context;
  if (!context || typeof context !== "object" || Array.isArray(context)) {
    return null;
  }
  const jobInfo = (context as Record<string, unknown>).job_info;
  if (!jobInfo || typeof jobInfo !== "object" || Array.isArray(jobInfo)) {
    return null;
  }
  return jobInfo as Record<string, unknown>;
}

function errorToolResult(message: string, details: Record<string, unknown> = {}) {
  return {
    content: [{ type: "text" as const, text: message }],
    details: { error: message, ...details },
    isError: true,
  };
}

function createFlakyToolsExtension(payload: AgentPayload) {
  return (pi: ExtensionAPI) => {
    pi.registerTool({
      name: "flaky_reproduce",
      label: "Reproduce flaky test",
      description:
        "Run pytest reproduction/verification for the target repo. Returns compact JSON. Use node_ids and/or test_paths for structured explicit test selection, command_prefix to supply a clean pytest prefix (for example pytest -q or python3 -m pytest), repeat to check flakiness, seeds for fixed pytest-randomly seeds, and order/orders for deterministic collected-test orders (default/reverse/failed-first/failed-last). Supplying seeds and/or orders returns one concise pass/fail matrix. Invalid/truncated job commands degrade to default pytest.",
      promptSnippet: "Reproduce the flaky test locally with compact results",
      parameters: Type.Object({
        repeat: Type.Optional(
          Type.Number({ description: "Number of runs (1-50, default 1)" })
        ),
        seeds: Type.Optional(
          Type.Array(
            Type.Number(),
            { description: "Fixed pytest-randomly seeds to run (do not combine with order)" }
          )
        ),
        order: Type.Optional(
          Type.String({
            description:
              "Single deterministic collected-test order: default, reverse, failed-first, or failed-last",
          })
        ),
        orders: Type.Optional(
          Type.Array(
            Type.String(),
            {
              description:
                "Multiple deterministic order modes for matrix mode: default, reverse, failed-first, failed-last",
            }
          )
        ),
        command: Type.Optional(
          Type.String({ description: "Override the pytest command from job info" })
        ),
        command_prefix: Type.Optional(
          Type.String({
            description:
              "Structured pytest prefix for explicit runs, e.g. 'pytest -q' or 'python3 -m pytest'",
          })
        ),
        node_ids: Type.Optional(
          Type.Array(Type.String(), {
            description: "Explicit pytest node IDs to run in the supplied order",
          })
        ),
        test_paths: Type.Optional(
          Type.Array(Type.String(), {
            description: "Explicit test file/directory paths to run",
          })
        ),
        include_output: Type.Optional(
          Type.Boolean({ description: "Include truncated command output in the result" })
        ),
        timeout_seconds: Type.Optional(
          Type.Number({ description: "Timeout per run in seconds (default 120)" })
        ),
      }),
      async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
        const jobInfo = getPreloadedJobInfo(payload);
        if (!jobInfo) {
          return errorToolResult("No preloaded job info available for reproduction.");
        }

        const repeat = Math.min(Math.max(Math.trunc(params.repeat ?? 1), 1), 50);
        const timeoutSeconds = Math.min(
          Math.max(Math.trunc(params.timeout_seconds ?? 120), 1),
          3600
        );
        const seeds = params.seeds ?? [];
        const args = [FLAKY_REPRODUCE_SCRIPT_PATH];
        if (repeat !== 1) args.push("--repeat", String(repeat));
        if (seeds.length > 0) {
          args.push("--seeds", seeds.map((seed) => String(Math.trunc(seed))).join(","));
        }
        if (params.order) args.push("--order", params.order);
        if (params.orders && params.orders.length > 0) {
          args.push("--orders", params.orders.join(","));
        }
        if (params.command) args.push("--command", params.command);
        if (params.command_prefix) {
          args.push("--command-prefix", params.command_prefix);
        }
        if (params.node_ids && params.node_ids.length > 0) {
          args.push("--node-ids-json", JSON.stringify(params.node_ids));
        }
        if (params.test_paths && params.test_paths.length > 0) {
          args.push("--test-paths-json", JSON.stringify(params.test_paths));
        }
        if (params.include_output) args.push("--include-output");
        args.push("--timeout", String(timeoutSeconds));

        const orderCount =
          (params.orders?.length ?? 0) + (params.order ? 1 : 0);
        const matrixRuns =
          (seeds.length > 0 ? seeds.length * repeat : 0) +
          (orderCount > 0 ? orderCount * repeat : 0);
        const runCount = matrixRuns > 0 ? matrixRuns : repeat;
        const result = spawnSync("python3", args, {
          cwd: ctx.cwd || process.cwd(),
          env: process.env,
          input: JSON.stringify(jobInfo),
          encoding: "utf8",
          timeout: (timeoutSeconds * runCount + 10) * 1000,
          maxBuffer: 10 * 1024 * 1024,
        });

        if (result.error) {
          return errorToolResult(
            `flaky_reproduce failed: ${result.error.message}`
          );
        }
        const stdout = (result.stdout || "").trim();
        if (result.status !== 0) {
          const detail = (result.stderr || stdout || "unknown error").trim();
          return errorToolResult(`flaky_reproduce failed: ${detail}`);
        }

        let details: Record<string, unknown> = {};
        try {
          const parsed = JSON.parse(stdout);
          if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
            details = parsed as Record<string, unknown>;
          }
        } catch {
          // Return raw output as text below.
        }
        return {
          content: [{ type: "text" as const, text: stdout || "{}" }],
          details,
        };
      },
    });

    pi.registerTool({
      name: "flaky_bisect",
      label: "Bisect flaky test order",
      description:
        "Bisect a known failing ordered batch of pytest node IDs (for example from a failing CI shard) to a minimal toxic combo. Runs the batch in the supplied order with pytest-randomly disabled, then delta-debugs while preserving relative order. Use flaky_reproduce to verify the returned combo.",
      promptSnippet:
        "Bisect a known failing ordered batch to a toxic test combination",
      parameters: Type.Object({
        batch: Type.Array(
          Type.String(),
          {
            description:
              "Known failing batch of pytest node IDs in their CI execution order",
          }
        ),
        target: Type.Optional(
          Type.String({
            description:
              "Target failing pytest node ID (default: first failed test from job info)",
          })
        ),
        max_evals: Type.Optional(
          Type.Number({ description: "Maximum test invocations (1-500, default 60)" })
        ),
        timeout_seconds: Type.Optional(
          Type.Number({ description: "Timeout per invocation in seconds (default 120)" })
        ),
      }),
      async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
        const jobInfo = getPreloadedJobInfo(payload);
        if (!jobInfo) {
          return errorToolResult("No preloaded job info available for bisect.");
        }

        const maxEvals = Math.min(Math.max(Math.trunc(params.max_evals ?? 60), 1), 500);
        const timeoutSeconds = Math.min(
          Math.max(Math.trunc(params.timeout_seconds ?? 120), 1),
          3600
        );
        if (!params.batch || params.batch.length === 0) {
          return errorToolResult(
            "flaky_bisect requires a non-empty ordered batch of test node IDs."
          );
        }
        const args = [FLAKY_BISECT_SCRIPT_PATH];
        args.push("--batch-json", JSON.stringify(params.batch));
        if (params.target) args.push("--target", params.target);
        args.push("--max-evals", String(maxEvals));
        args.push("--timeout", String(timeoutSeconds));

        const result = spawnSync("python3", args, {
          cwd: ctx.cwd || process.cwd(),
          env: process.env,
          input: JSON.stringify(jobInfo),
          encoding: "utf8",
          timeout: (timeoutSeconds * maxEvals + 10) * 1000,
          maxBuffer: 10 * 1024 * 1024,
        });

        if (result.error) {
          return errorToolResult(`flaky_bisect failed: ${result.error.message}`);
        }
        const stdout = (result.stdout || "").trim();
        if (result.status !== 0) {
          const detail = (result.stderr || stdout || "unknown error").trim();
          return errorToolResult(`flaky_bisect failed: ${detail}`);
        }

        let details: Record<string, unknown> = {};
        try {
          const parsed = JSON.parse(stdout);
          if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
            details = parsed as Record<string, unknown>;
          }
        } catch {
          // Return raw output as text below.
        }
        return {
          content: [{ type: "text" as const, text: stdout || "{}" }],
          details,
        };
      },
    });

    pi.registerTool({
      name: "flaky_search",
      label: "Search repository code",
      description:
        "Structured repository regex search (grep/rg alternative) with path/glob filters, optional context lines, and token-bounded JSON output.",
      promptSnippet: "Search repository files with regex and bounded context output",
      parameters: Type.Object({
        pattern: Type.String({ description: "Regex or fixed string to search for" }),
        paths: Type.Optional(
          Type.Array(Type.String(), {
            description: "Optional files/directories to search (default: repo tree)",
          })
        ),
        globs: Type.Optional(
          Type.Array(Type.String(), {
            description: "Optional glob filters, e.g. [\"*.py\",\"tests/**\"]",
          })
        ),
        context_lines: Type.Optional(
          Type.Number({ description: "Context lines before/after matches (0-10, default 0)" })
        ),
        max_matches: Type.Optional(
          Type.Number({ description: "Maximum matches to return (1-500, default 50)" })
        ),
        fixed_strings: Type.Optional(
          Type.Boolean({ description: "Treat pattern as literal text (default false)" })
        ),
        case_sensitive: Type.Optional(
          Type.Boolean({ description: "Case-sensitive search (default true)" })
        ),
      }),
      async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
        const contextLines = Math.min(
          Math.max(Math.trunc(params.context_lines ?? 0), 0),
          10
        );
        const maxMatches = Math.min(
          Math.max(Math.trunc(params.max_matches ?? 50), 1),
          500
        );
        const args = [FLAKY_CODE_SEARCH_SCRIPT_PATH];
        if (params.paths && params.paths.length > 0) {
          args.push("--paths-json", JSON.stringify(params.paths));
        }
        if (params.globs && params.globs.length > 0) {
          args.push("--globs-json", JSON.stringify(params.globs));
        }
        args.push("--context-lines", String(contextLines));
        args.push("--max-matches", String(maxMatches));
        if (params.fixed_strings) args.push("--fixed-strings");
        if (params.case_sensitive === false) args.push("--ignore-case");
        args.push("--", params.pattern);

        const result = spawnSync("python3", args, {
          cwd: ctx.cwd || process.cwd(),
          env: process.env,
          encoding: "utf8",
          timeout: 60_000,
          maxBuffer: 10 * 1024 * 1024,
        });

        if (result.error) {
          return errorToolResult(`flaky_search failed: ${result.error.message}`);
        }
        const stdout = (result.stdout || "").trim();
        if (result.status !== 0) {
          const detail = (result.stderr || stdout || "unknown error").trim();
          return errorToolResult(`flaky_search failed: ${detail}`);
        }

        let details: Record<string, unknown> = {};
        try {
          const parsed = JSON.parse(stdout);
          if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
            details = parsed as Record<string, unknown>;
          }
        } catch {
          // Return raw output as text below.
        }
        return {
          content: [{ type: "text" as const, text: stdout || "{}" }],
          details,
        };
      },
    });

    pi.registerTool({
      name: "flaky_scan_isolation",
      label: "Scan test isolation risks",
      description:
        "Static AST scan of the target Python repo for shared mutable class state, mutated module globals, fixtures that mutate shared state without teardown, and tests that mutate/read shared state. Returns compact findings with file/line references.",
      promptSnippet:
        "Scan Python tests for shared mutable state and order-dependent side effects",
      parameters: Type.Object({
        paths: Type.Optional(
          Type.Array(Type.String(), {
            description:
              "Optional files/directories to scan (default: current repo tree)",
          })
        ),
        max_findings: Type.Optional(
          Type.Number({ description: "Maximum findings to return (1-1000, default 200)" })
        ),
      }),
      async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
        const maxFindings = Math.min(
          Math.max(Math.trunc(params.max_findings ?? 200), 1),
          1000
        );
        const args = [FLAKY_SCAN_ISOLATION_SCRIPT_PATH];
        if (params.paths && params.paths.length > 0) {
          args.push("--paths-json", JSON.stringify(params.paths));
        }
        args.push("--max-findings", String(maxFindings));

        const result = spawnSync("python3", args, {
          cwd: ctx.cwd || process.cwd(),
          env: process.env,
          encoding: "utf8",
          timeout: 120_000,
          maxBuffer: 10 * 1024 * 1024,
        });

        if (result.error) {
          return errorToolResult(
            `flaky_scan_isolation failed: ${result.error.message}`
          );
        }
        const stdout = (result.stdout || "").trim();
        if (result.status !== 0) {
          const detail = (result.stderr || stdout || "unknown error").trim();
          return errorToolResult(`flaky_scan_isolation failed: ${detail}`);
        }

        let details: Record<string, unknown> = {};
        try {
          const parsed = JSON.parse(stdout);
          if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
            details = parsed as Record<string, unknown>;
          }
        } catch {
          // Return raw output as text below.
        }
        return {
          content: [{ type: "text" as const, text: stdout || "{}" }],
          details,
        };
      },
    });
  };
}

function parseAgentPayload(raw: string): AgentPayload {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error(
      'Agent payload must be valid JSON, e.g. {"job_id":"140171144437","repo":"OWNER/REPO"}'
    );
  }

  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("Agent payload must be a JSON object");
  }

  const record = parsed as Record<string, unknown>;
  const jobId = record.job_id;
  if (typeof jobId !== "string" && typeof jobId !== "number") {
    throw new Error("Agent payload must include job_id as a string or number");
  }
  const repo = typeof record.repo === "string" ? record.repo : undefined;
  return {
    job_id: jobId,
    repo,
    context: record.context,
  };
}

function buildTaskPrompt(payload: AgentPayload): string {
  if (payload.context === undefined) {
    return FLAKY_REMEDIATOR_TASK_PROMPT;
  }
  return (
    FLAKY_REMEDIATOR_TASK_PROMPT +
    "\n\nPreloaded deterministic context:\n" +
    JSON.stringify(payload.context)
  );
}

function safePathPart(value: string | number | undefined, fallback: string): string {
  const raw = value === undefined || value === null ? "" : String(value);
  const safe = raw.replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^_+|_+$/g, "");
  return safe || fallback;
}

function flakySessionDir(payload: AgentPayload): string {
  const repo = safePathPart(payload.repo, "unknown-repo");
  const job = safePathPart(payload.job_id, "unknown-job");
  return join(
    homedir(),
    ".pi",
    "agent",
    "sessions",
    "flaky-remediator",
    repo,
    job
  );
}

/**
 * Run a single prompt through the Pi agent.
 */
export async function runAgent(
  prompt: string,
  options: RunAgentOptions = {}
): Promise<void> {
  const normalizedPrompt = prompt.trim();
  if (!normalizedPrompt) {
    throw new Error("Prompt must not be empty.");
  }

  const cwd = options.cwd || process.cwd();
  const { settingsManager, modelRuntime, model } = await createAgentEnvironment({ cwd });

  const resourceLoader = new DefaultResourceLoader({
    cwd,
    agentDir: getAgentDir(),
    settingsManager,
    noExtensions: true,
    systemPrompt: FLAKY_REMEDIATOR_SYSTEM_PROMPT,
    extensionFactories: options.payload
      ? [createFlakyToolsExtension(options.payload)]
      : [],
  });
  await resourceLoader.reload();

  const { session } = await createAgentSession({
    cwd,
    settingsManager,
    modelRuntime,
    model,
    resourceLoader,
    // noTools: "all",
    // Persist the flaky subagent session in a separate directory keyed by
    // repo + job_id so snapshot restores can continue it without colliding
    // with the top-level general agent session.
    sessionManager: SessionManager.continueRecent(
      cwd,
      flakySessionDir(options.payload || { job_id: "unknown-job" })
    ),
  });

  if (session.model) {
    console.log(`[agent] model: ${session.model.provider}/${session.model.id}`);
  }
  if (options.payload) {
    console.log(`[agent] flaky session dir: ${flakySessionDir(options.payload)}`);
  }

  let atLineStart = true;

  const printLine = (line: string) => {
    if (!atLineStart) {
      process.stdout.write("\n");
    }
    process.stdout.write(`${line}\n`);
    atLineStart = true;
  };

  const writeText = (text: string) => {
    if (!text) return;
    process.stdout.write(text);
    atLineStart = text.endsWith("\n");
  };

  const truncate = (value: string, maxLength = 300) => {
    if (value.length <= maxLength) return value;
    return `${value.slice(0, maxLength)}...`;
  };

  const formatArgs = (args: unknown) => {
    if (!args || typeof args !== "object") return "";

    const values = args as Record<string, unknown>;
    if (typeof values.command === "string") {
      return truncate(values.command, 300);
    }

    // Avoid dumping full file contents from read/write/edit tool args.
    const skippedKeys = new Set([
      "content",
      "newText",
      "oldText",
      "old_string",
      "new_string",
      "text",
      "patch",
      "source",
    ]);
    const summary: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(values)) {
      if (skippedKeys.has(key)) continue;
      if (typeof value === "string") {
        summary[key] = truncate(value, 120);
      } else if (typeof value === "number" || typeof value === "boolean") {
        summary[key] = value;
      }
    }

    const entries = Object.entries(summary);
    if (entries.length === 0) return "";
    return entries
      .map(([key, value]) =>
        entries.length === 1 ? String(value) : `${key}=${String(value)}`
      )
      .join(" ");
  };

  const formatResult = (result: unknown) => {
    if (typeof result === "string") return truncate(result, 500);
    if (
      result &&
      typeof result === "object" &&
      "content" in result &&
      Array.isArray((result as { content?: unknown }).content)
    ) {
      const text = (result as { content: Array<{ type?: string; text?: string }> }).content
        .filter((part) => part?.type === "text" && typeof part.text === "string")
        .map((part) => part.text)
        .join("\n");
      if (text) return truncate(text, 500);
    }
    try {
      return truncate(JSON.stringify(result) ?? String(result), 500);
    } catch {
      return truncate(String(result), 500);
    }
  };

  const unsubscribe = session.subscribe((event) => {
    switch (event.type) {
      case "message_update":
        if (event.assistantMessageEvent.type === "text_delta") {
          writeText(event.assistantMessageEvent.delta);
        }
        break;
      case "tool_execution_start":
        printLine(`[tool] ${event.toolName}: ${formatArgs(event.args)}`);
        break;
      case "tool_execution_end": {
        const status = event.isError ? "failed" : "done";
        const duration =
          event.durationMs !== undefined ? ` (${event.durationMs}ms)` : "";
        printLine(`[tool] ${event.toolName} ${status}${duration}`);
        if (event.isError) {
          const result = formatResult(event.result);
          if (result) {
            printLine(`  ${result.replace(/\n/g, "\n  ")}`);
          }
        }
        break;
      }
      case "auto_retry_start":
        printLine(
          `[agent] retry ${event.attempt}/${event.maxAttempts} in ${event.delayMs}ms: ${event.errorMessage}`
        );
        break;
      case "auto_retry_end":
        if (!event.success) {
          printLine(`[agent] retry failed: ${event.finalError ?? "unknown error"}`);
        }
        break;
      case "compaction_start":
        printLine(`[agent] compacting context (${event.reason})`);
        break;
      case "compaction_end":
        printLine(
          `[agent] compaction ${event.aborted ? "aborted" : "complete"}`
        );
        break;
    }
  });

  try {
    await session.prompt(normalizedPrompt);
    console.log();
  } finally {
    unsubscribe();
    session.dispose();
  }
}

async function main(): Promise<void> {
  const rawPayload = process.argv.slice(2).join(" ").trim();
  if (!rawPayload) {
    console.error(
      'Usage: node dist/index.js \'{"job_id":"140171144437","repo":"OWNER/REPO"}'
    );
    process.exitCode = 1;
    return;
  }

  const payload = parseAgentPayload(rawPayload);
  await runAgent(buildTaskPrompt(payload), { payload });
}

const isEntrypoint =
  process.argv[1] !== undefined &&
  fileURLToPath(import.meta.url) === process.argv[1];

if (isEntrypoint) {
  main().catch((error: unknown) => {
    console.error("[agent] failed.", error);
    process.exitCode = 1;
  });
}
