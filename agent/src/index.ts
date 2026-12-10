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
 *
 * The agent has no tools enabled and no extensions loaded. Pi SDK details stay
 * contained in this file; credentials and model selection come from settings.ts.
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
    noTools: "all",
    sessionManager: SessionManager.inMemory(cwd),
  });

  if (session.model) {
    console.log(`[agent] model: ${session.model.provider}/${session.model.id}`);
  }

  const unsubscribe = session.subscribe((event) => {
    if (event.type === "message_update") {
      if (event.assistantMessageEvent.type === "text_delta") {
        process.stdout.write(event.assistantMessageEvent.delta);
      }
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
