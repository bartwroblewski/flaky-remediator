import readline from "node:readline/promises";
import { stdin as input, stdout as output } from "node:process";
import { createAgentSession, ModelRuntime } from "@earendil-works/pi-coding-agent";

// Ensure Gemini API key is available
const apiKey = process.env.GEMINI_API_KEY || process.env.GOOGLE_API_KEY;
if (!apiKey) {
  console.error("\x1b[31mError: GEMINI_API_KEY is not set.\x1b[0m");
  console.error("Please provide your Gemini API key via the GEMINI_API_KEY environment variable.");
  process.exit(1);
}

// Prefer GEMINI_API_KEY if not already set
if (!process.env.GEMINI_API_KEY) {
  process.env.GEMINI_API_KEY = apiKey;
}

const modelId = process.env.GEMINI_MODEL || "gemini-3.8-flash";
const cwd = process.env.WORKSPACE_DIR || process.cwd();

// Initialize Pi Model Runtime
const modelRuntime = await ModelRuntime.create();
await modelRuntime.setRuntimeApiKey("google", apiKey);

// Validate and retrieve the Gemini model
const model = modelRuntime.getModel("google", modelId);
if (!model) {
  console.error(`\x1b[31mError: Gemini model "${modelId}" was not found.\x1b[0m`);
  const available = modelRuntime.getAllModels().filter((m) => m.provider === "google");
  console.error(`Available models: ${available.map((m) => m.id).join(", ")}`);
  process.exit(1);
}

// Create the Pi Agent Session
const { session } = await createAgentSession({
  modelRuntime,
  model,
  cwd,
});

// Subscribe to agent session events for output streaming and tool activity
session.subscribe((event) => {
  if (event.type === "message_update") {
    if (event.assistantMessageEvent.type === "text_delta") {
      process.stdout.write(event.assistantMessageEvent.delta);
    }
  } else if (event.type === "tool_execution_start") {
    const argsSummary = event.args ? ` ${JSON.stringify(event.args)}` : "";
    console.log(`\n\x1b[36m⚙ [Tool: ${event.toolName}]\x1b[0m${argsSummary}`);
  } else if (event.type === "tool_execution_end") {
    if (event.isError) {
      console.log(`\x1b[31m✖ [Tool Error: ${event.toolName}]\x1b[0m`);
    } else {
      console.log(`\x1b[32m✔ [Tool Complete: ${event.toolName}]\x1b[0m\n`);
    }
  } else if (
    event.type === "message_end" &&
    event.message.role === "assistant" &&
    event.message.errorMessage
  ) {
    console.error(`\n\x1b[31m[Agent Error: ${event.message.errorMessage}]\x1b[0m`);
  }
});

// Single-shot mode: Prompt passed as command-line arguments
const cliArgs = process.argv.slice(2);
if (cliArgs.length > 0) {
  const promptText = cliArgs.join(" ");
  try {
    await session.prompt(promptText);
    console.log();
  } catch (error) {
    console.error("\x1b[31mExecution error:\x1b[0m", error);
    process.exit(1);
  } finally {
    session.dispose();
  }
  process.exit(0);
}

// Interactive REPL mode: No arguments passed
console.log(`\x1b[1;34m=== Pi Agent (Gemini) ===\x1b[0m`);
console.log(`Model:     \x1b[33m${model.provider}/${model.id}\x1b[0m`);
console.log(`Workspace: \x1b[33m${cwd}\x1b[0m`);
console.log(`Tools:     \x1b[33m${session.getActiveToolNames().join(", ")}\x1b[0m`);
console.log(`Type your prompt and press Enter. Type 'exit' or 'quit' to end the session.\n`);

const rl = readline.createInterface({ input, output });

let running = true;
const cleanup = () => {
  if (running) {
    running = false;
    session.dispose();
    rl.close();
    process.exit(0);
  }
};

process.on("SIGINT", cleanup);
process.on("SIGTERM", cleanup);

try {
  while (running) {
    const userInput = await rl.question("\x1b[1;32mpi>\x1b[0m ");
    const trimmed = userInput.trim();

    if (!trimmed) continue;
    if (trimmed.toLowerCase() === "exit" || trimmed.toLowerCase() === "quit") {
      break;
    }

    try {
      await session.prompt(trimmed);
      console.log();
    } catch (err) {
      console.error("\x1b[31mPrompt error:\x1b[0m", err);
    }
  }
} finally {
  cleanup();
}
