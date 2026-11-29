import { createAgentSession, SessionManager } from "@earendil-works/pi-coding-agent";
import { createAgentSettings } from "./settings.js";

export interface FailureItem {
  test: string;
  message: string;
  traceback: string;
}

export interface FlakyRemediatorPayload {
  run_id: string;
  repository: string;
  commit: string;
  failures: FailureItem[];
}

export interface RunAgentOptions {
  cwd?: string;
}

/**
 * Runs the Pi agent with the structured payload object.
 */
export async function runAgent(
  payload: FlakyRemediatorPayload,
  options: RunAgentOptions = {}
): Promise<void> {
  const cwd = options.cwd || process.env.WORKSPACE_DIR || process.cwd();
  const settingsManager = createAgentSettings({ cwd });

  const { session } = await createAgentSession({
    cwd,
    settingsManager,
    sessionManager: SessionManager.inMemory(cwd),
  });

  session.subscribe((event) => {
    if (event.type === "message_update") {
      if (event.assistantMessageEvent.type === "text_delta") {
        process.stdout.write(event.assistantMessageEvent.delta);
      }
    }
  });

  try {
    await session.prompt("dummy prompt");
    console.log();
  } finally {
    session.dispose();
  }
}
