import {
  createAgentSession,
  DefaultResourceLoader,
  getAgentDir,
  SessionManager,
} from "@earendil-works/pi-coding-agent";
import { fileURLToPath } from "node:url";
import { createAgentEnvironment } from "./settings.js";

export interface RunAgentOptions {
  cwd?: string;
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
  const prompt =
    process.argv.slice(2).join(" ").trim() ||
    process.env.PROMPT?.trim();

  if (!prompt) {
    console.error('Usage: node dist/index.js "<prompt>"');
    process.exitCode = 1;
    return;
  }

  await runAgent(prompt);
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
