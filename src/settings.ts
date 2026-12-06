import {
  ModelRuntime,
  SettingsManager,
} from "@earendil-works/pi-coding-agent";

export interface AgentSettingsOptions {
  cwd?: string;
}

/**
 * Credentials come exclusively from environment variables. Stored auth.json
 * credentials and models.json are intentionally ignored.
 */
const envOnlyCredentials = {
  async read() {
    return undefined;
  },
  async list() {
    return [];
  },
  async modify() {
    return undefined;
  },
  async delete() {},
};

function resolveModelFromEnv(modelRuntime: ModelRuntime) {
  const requested = process.env.LLM_MODEL?.trim();
  if (!requested) {
    return undefined;
  }

  const separator = requested.indexOf("/");
  if (separator > 0) {
    const provider = requested.slice(0, separator);
    const modelId = requested.slice(separator + 1);
    return modelRuntime.getModel(provider, modelId);
  }

  const candidates = [
    ...modelRuntime.getAvailableSnapshot(),
    ...modelRuntime.getModels(),
  ];

  return candidates.find(
    (model) => model.id === requested || `${model.provider}/${model.id}` === requested
  );
}

export async function createAgentEnvironment(options: AgentSettingsOptions = {}) {
  const cwd = options.cwd || process.env.WORKSPACE_DIR || process.cwd();
  const apiKey = process.env.API_KEY?.trim();

  const settingsManager = SettingsManager.inMemory();
  const modelRuntime = await ModelRuntime.create({
    credentials: envOnlyCredentials,
    modelsPath: null,
  });
  const model = resolveModelFromEnv(modelRuntime);

  if (model && apiKey) {
    await modelRuntime.setRuntimeApiKey(model.provider, apiKey);
  }

  if (process.env.LLM_MODEL && !model) {
    console.warn(
      `Warning (LLM_MODEL): model '${process.env.LLM_MODEL}' was not found.`
    );
  }

  return { cwd, settingsManager, modelRuntime, model };
}
