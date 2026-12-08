import {
  createAgentSession,
  DefaultResourceLoader,
  getAgentDir,
  SessionManager,
} from "@earendil-works/pi-coding-agent";
import piOtelExtension from "pi-otel";
import { createAgentEnvironment } from "./settings.js";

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

function buildPrompt(payload: FlakyRemediatorPayload): string {
  const failures = payload.failures
    .map(
      (failure, index) => [
        `### Failure ${index + 1}: ${failure.test}`,
        `Message: ${failure.message}`,
        "Traceback:",
        "```text",
        failure.traceback,
        "```",
      ].join("\n")
    )
    .join("\n\n");

  return [
    "You are remediating flaky tests in a repository.",
    "",
    `Run ID: ${payload.run_id}`,
    `Repository: ${payload.repository}`,
    `Commit: ${payload.commit}`,
    `Failing tests: ${payload.failures.length}`,
    "",
    "Investigate the failures, identify likely flakiness causes, make minimal fixes in the workspace,",
    "and run the most relevant tests to validate the changes.",
    "",
    failures,
    "",
    "Finish with a concise summary of what you changed and which validation commands you ran.",
  ].join("\n");
}

/**
 * Runs the Pi agent with the structured payload object.
 *
 * OpenTelemetry is provided by the pi-otel extension. This function does not
 * instrument the HTTP server or create spans manually.
 */
export async function runAgent(
  payload: FlakyRemediatorPayload,
  options: RunAgentOptions = {}
): Promise<void> {
  const cwd = options.cwd || process.env.WORKSPACE_DIR || process.cwd();
  const { settingsManager, modelRuntime, model } = await createAgentEnvironment({ cwd });

  const resourceLoader = new DefaultResourceLoader({
    cwd,
    agentDir: getAgentDir(),
    settingsManager,
    noExtensions: true,
    extensionFactories: [piOtelExtension],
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

  await session.bindExtensions({});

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
    // await session.prompt(buildPrompt(payload));
    await session.prompt('what is a good weather');
    console.log();
  } finally {
    unsubscribe();
    session.dispose();
  }
}
