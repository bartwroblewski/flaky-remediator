import {
  createAgentSession,
  DefaultResourceLoader,
  getAgentDir,
  SessionManager,
} from "@earendil-works/pi-coding-agent";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { createAgentEnvironment } from "./settings.js";

export interface AgentPayload {
  job_id: string | number;
  repo?: string;
}

export interface RunAgentOptions {
  cwd?: string;
  payload?: AgentPayload;
}

const FLAKY_JOB_INFO_SCRIPT_PATH = fileURLToPath(
  new URL("../scripts/fetch_flaky_job_info.py", import.meta.url)
);
const FLAKY_PREPARE_REPO_SCRIPT_PATH = fileURLToPath(
  new URL("../scripts/prepare_target_repo.py", import.meta.url)
);
const FLAKY_REPRODUCE_SCRIPT_PATH = fileURLToPath(
  new URL("../scripts/reproduce_flaky_test.py", import.meta.url)
);

const FLAKY_REMEDIATOR_SYSTEM_PROMPT = `You are flaky-remediator, an autonomous specialist agent for diagnosing and fixing flaky tests.

You work inside the target repository in the current working directory. Use the preloaded GitHub job context and baseline reproduction result to understand the failed job, identify the minimal root cause, apply a focused fix, and verify it. Prefer test isolation and minimal diffs over broad refactors. Do not invent job metadata; rely on the provided context and the repository itself.`;

const FLAKY_REMEDIATOR_TASK_PROMPT =
  "Investigate and fix the flaky test failure described in the preloaded GitHub job context.";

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
  return { job_id: jobId, repo };
}

function createFlakyJobBootstrapExtension(payload: AgentPayload) {
  return (pi: ExtensionAPI) => {
    let loaded = false;

    pi.on("before_agent_start", async () => {
      if (loaded) return;
      loaded = true;

      console.log(`[flaky-job-info] preloading GitHub job ${payload.job_id}...`);
      const scriptArgs = [FLAKY_JOB_INFO_SCRIPT_PATH, String(payload.job_id)];
      if (payload.repo) {
        scriptArgs.push("--repo", payload.repo);
      }

      const result = spawnSync("python3", scriptArgs, {
        cwd: process.cwd(),
        env: process.env,
        encoding: "utf8",
        timeout: 120_000,
        maxBuffer: 10 * 1024 * 1024,
      });

      if (result.error) {
        throw result.error;
      }
      if (result.status !== 0) {
        const detail = (result.stderr || result.stdout || "unknown error").trim();
        console.error(`[flaky-job-info] failed: ${detail}`);
        throw new Error(`flaky job bootstrap failed: ${detail}`);
      }

      const context = result.stdout.trim();
      if (!context) return;

      console.log("[flaky-job-info] context ready");

      console.log("[flaky-prepare] checking out failing commit...");
      const prepareResult = spawnSync(
        "python3",
        [FLAKY_PREPARE_REPO_SCRIPT_PATH],
        {
          cwd: process.cwd(),
          env: process.env,
          input: context,
          encoding: "utf8",
          timeout: 180_000,
          maxBuffer: 10 * 1024 * 1024,
        }
      );

      let workspaceContext: string;
      let workspaceReady = false;
      if (prepareResult.error) {
        console.warn(`[flaky-prepare] failed: ${prepareResult.error.message}`);
        workspaceContext = JSON.stringify({
          checked_out: false,
          error: prepareResult.error.message,
        });
      } else if (prepareResult.status !== 0) {
        const detail = (
          prepareResult.stderr ||
          prepareResult.stdout ||
          "unknown error"
        ).trim();
        console.warn(`[flaky-prepare] failed: ${detail}`);
        workspaceContext = JSON.stringify({
          checked_out: false,
          error: detail,
        });
      } else {
        workspaceContext = prepareResult.stdout.trim();
        workspaceReady = true;
        console.log("[flaky-prepare] workspace ready");
      }

      let reproductionContext: string;
      if (!workspaceReady) {
        console.warn("[flaky-reproduce] skipped: workspace checkout failed");
        reproductionContext = JSON.stringify({
          reproduced: false,
          error: "skipped: workspace checkout failed",
        });
      } else {
        console.log("[flaky-reproduce] running baseline reproduction...");
        const reproduceResult = spawnSync(
          "python3",
          [FLAKY_REPRODUCE_SCRIPT_PATH],
          {
            cwd: process.cwd(),
            env: process.env,
            input: context,
            encoding: "utf8",
            timeout: 180_000,
            maxBuffer: 10 * 1024 * 1024,
          }
        );

        if (reproduceResult.error) {
          console.warn(
            `[flaky-reproduce] failed: ${reproduceResult.error.message}`
          );
          reproductionContext = JSON.stringify({
            reproduced: false,
            error: reproduceResult.error.message,
          });
        } else if (reproduceResult.status !== 0) {
          const detail = (
            reproduceResult.stderr ||
            reproduceResult.stdout ||
            "unknown error"
          ).trim();
          console.warn(`[flaky-reproduce] failed: ${detail}`);
          reproductionContext = JSON.stringify({
            reproduced: false,
            error: detail,
          });
        } else {
          reproductionContext = reproduceResult.stdout.trim();
          console.log("[flaky-reproduce] baseline complete");
        }
      }

      return {
        message: {
          customType: "flaky-job-info",
          content:
            "Deterministic flaky job info preloaded by fetch_flaky_job_info.py:\n" +
            context +
            "\n\nWorkspace preparation result from prepare_target_repo.py:\n" +
            workspaceContext +
            "\n\nBaseline reproduction result from reproduce_flaky_test.py:\n" +
            reproductionContext,
          display: true,
        },
      };
    });
  };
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
      ? [createFlakyJobBootstrapExtension(options.payload)]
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
    sessionManager: SessionManager.inMemory(cwd),
  });

  if (session.model) {
    console.log(`[agent] model: ${session.model.provider}/${session.model.id}`);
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
      'Usage: node dist/index.js \'{"job_id":"140171144437","repo":"OWNER/REPO"}\''
    );
    process.exitCode = 1;
    return;
  }

  const payload = parseAgentPayload(rawPayload);
  await runAgent(FLAKY_REMEDIATOR_TASK_PROMPT, { payload });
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
