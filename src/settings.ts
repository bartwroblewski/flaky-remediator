import { SettingsManager } from "@earendil-works/pi-coding-agent";

export interface AgentSettingsOptions {
  cwd?: string;
}

/**
 * Creates the agent settings manager using Pi's normal configuration discovery.
 * Provider, model, and credentials are resolved by Pi from the environment and
 * any configured settings.
 */
export function createAgentSettings(options: AgentSettingsOptions = {}): SettingsManager {
  const cwd = options.cwd || process.env.WORKSPACE_DIR || process.cwd();
  const settingsManager = SettingsManager.create(cwd);

  const settingsErrors = settingsManager.drainErrors();
  if (settingsErrors.length > 0) {
    for (const { scope, error } of settingsErrors) {
      console.warn(`Warning (${scope} settings): ${error.message}`);
    }
  }

  return settingsManager;
}
