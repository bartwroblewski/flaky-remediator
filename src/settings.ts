import { SettingsManager } from "@earendil-works/pi-coding-agent";

export interface AgentSettingsOptions {
  cwd?: string;
  model?: string;
}

/**
 * Creates and configures SettingsManager for the agent, targeting Gemini.
 * Follows the Pi SDK settings pattern (SettingsManager.create + applyOverrides):
 * https://github.com/earendil-works/pi/blob/main/packages/coding-agent/examples/sdk/10-settings.ts
 */
export function createAgentSettings(options: AgentSettingsOptions = {}): SettingsManager {
  const cwd = options.cwd || process.env.WORKSPACE_DIR || process.cwd();
  const defaultModel = options.model || process.env.GEMINI_MODEL || "gemini-3.8-flash";

  // Validate Gemini API key upfront
  const apiKey = process.env.GEMINI_API_KEY || process.env.GOOGLE_API_KEY;
  if (!apiKey) {
    console.error("\x1b[31mError: GEMINI_API_KEY is not set.\x1b[0m");
    console.error("Please provide your Gemini API key via the GEMINI_API_KEY environment variable.");
    process.exit(1);
  }

  // Ensure GEMINI_API_KEY is set in process environment
  if (!process.env.GEMINI_API_KEY) {
    process.env.GEMINI_API_KEY = apiKey;
  }

  // Load existing settings (merged global + project settings from cwd)
  const settingsManager = SettingsManager.create(cwd);

  // Override settings to use Gemini
  settingsManager.applyOverrides({
    defaultProvider: "google",
    defaultModel,
  });

  // Explicitly set default provider and model for fallback resolution
  settingsManager.setDefaultModelAndProvider("google", defaultModel);

  // Surface any settings I/O errors
  const settingsErrors = settingsManager.drainErrors();
  if (settingsErrors.length > 0) {
    for (const { scope, error } of settingsErrors) {
      console.warn(`Warning (${scope} settings): ${error.message}`);
    }
  }

  return settingsManager;
}
