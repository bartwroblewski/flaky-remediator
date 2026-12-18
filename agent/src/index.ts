import {
  createAgentSession,
  DefaultResourceLoader,
  getAgentDir,
  SessionManager,
} from "@earendil-works/pi-coding-agent";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { Type } from "typebox";
import { createAgentEnvironment } from "./settings.js";

export interface AgentPayload {
  job_id?: string | number;
  repo?: string;
  prompt?: string;
}

export interface RunAgentOptions {
  cwd?: string;
  payload?: AgentPayload;
}

const GENERAL_AGENT_SYSTEM_PROMPT = `You are a helpful coding agent working inside the target repository.

You can answer general coding questions about the repository and make changes when asked. For requests about flaky tests, failing CI jobs, or GitHub Actions job failures, call the flaky_remediator tool with the job ID and repository. That tool invokes a specialized flaky-test remediation subagent that fetches the job, checks out the failing commit, runs diagnostics, fixes/verifies the issue, and returns its result.`;

const DEFAULT_GENERAL_TASK_PROMPT =
  "Investigate and fix the flaky test failure for the configured GitHub job.";

const FLAKY_AGENT_RUNNER_SCRIPT = fileURLToPath(
  new URL("../scripts/run_flaky_agent.py", import.meta.url)
);

function parseAgentPayload(raw: string): AgentPayload {
  if (!raw.trim()) return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error("Agent payload must be valid JSON");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("Agent payload must be a JSON object");
  }
  const record = parsed as Record<string, unknown>;
  const jobId =
    typeof record.job_id === "string" || typeof record.job_id === "number"
      ? record.job_id
      : undefined;
  const repo = typeof record.repo === "string" ? record.repo.trim() : undefined;
  const prompt = typeof record.prompt === "string" ? record.prompt.trim() : undefined;
  return {
    job_id: jobId,
    repo: repo || undefined,
    prompt: prompt || undefined,
  };
}

function buildTaskPrompt(payload: AgentPayload): string {
  return payload.prompt || DEFAULT_GENERAL_TASK_PROMPT;
}

function errorToolResult(message: string, details: Record<string, unknown> = {}) {
  return {
    content: [{ type: "text" as const, text: message }],
    details: { error: message, ...details },
    isError: true,
  };
}

function tailText(text: string, maxChars = 12000): string {
  if (text.length <= maxChars) return text;
  return `... [truncated ${text.length - maxChars} chars]\n${text.slice(-maxChars)}`;
}

function createGeneralToolsExtension(payload: AgentPayload) {
  return (pi: ExtensionAPI) => {
    pi.registerTool({
      name: "flaky_remediator",
      label: "Invoke flaky-test remediator",
      description:
        "Invoke the specialized flaky-test remediation subagent for a structured GitHub Actions job. Use for flaky-test or failing-CI requests. If job_id/repo are omitted, uses the configured defaults. The subagent fetches job context, checks out the failing commit, runs diagnostics, fixes/verifies, and returns its output.",
      promptSnippet: "Invoke the specialized flaky-test remediator for a GitHub job",
      parameters: Type.Object({
        job_id: Type.Optional(
          Type.String({
            description:
              "GitHub Actions job ID (defaults to the configured job when omitted)",
          })
        ),
        repo: Type.Optional(
          Type.String({
            description:
              "Repository in OWNER/REPO form (defaults to the configured repo when omitted)",
          })
        ),
      }),
      async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
        const jobId = (params.job_id || payload.job_id || "").toString().trim();
        const repo = (params.repo || payload.repo || "").trim();
        if (!jobId || !repo) {
          return errorToolResult(
            "flaky_remediator requires job_id and repo (or configured defaults)."
          );
        }

        const subPayload = { job_id: jobId, repo };
        console.log(
          `[flaky_remediator] invoking subagent for ${repo} job ${jobId}`
        );
        const result = spawnSync(
          "python3",
          [FLAKY_AGENT_RUNNER_SCRIPT, JSON.stringify(subPayload)],
          {
            cwd: ctx.cwd || process.cwd(),
            env: process.env,
            encoding: "utf8",
            timeout: 1_800_000,
            maxBuffer: 20 * 1024 * 1024,
          }
        );

        if (result.error) {
          return errorToolResult(
            `flaky_remediator failed: ${result.error.message}`
          );
        }
        const output = `${result.stdout || ""}${result.stderr || ""}`.trim();
        if (result.status !== 0) {
          return errorToolResult(
            `flaky_remediator failed (exit ${result.status}):\n${tailText(output)}`
          );
        }
        return {
          content: [
            {
              type: "text" as const,
              text: tailText(output || "(flaky subagent produced no output)"),
            },
          ],
          details: { job_id: jobId, repo, returncode: result.status },
        };
      },
    });
  };
}

/**
 * Run a single prompt through the general Pi agent.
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
    systemPrompt: GENERAL_AGENT_SYSTEM_PROMPT,
    extensionFactories: [createGeneralToolsExtension(options.payload || {})],
  });
  await resourceLoader.reload();

  const { session } = await createAgentSession({
    cwd,
    settingsManager,
    modelRuntime,
    model,
    resourceLoader,
    sessionManager: SessionManager.continueRecent(cwd),
  });

  if (session.model) {
    console.log(`[agent] model: ${session.model.provider}/${session.model.id}`);
  }

  let atLineStart = true;

  const printLine = (line: string) => {
    if (!atLineStart) process.stdout.write("\n");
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
          if (result) printLine(`  ${result.replace(/\n/g, "\n  ")}`);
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
