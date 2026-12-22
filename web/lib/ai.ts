// The AI page: the choices, and which settings belong to which.

export const PROVIDER_KEY = "AI_LLM_PROVIDER";
// "None" first, and the default. `mock` and `ollama` exist in the code for tests and for later:
// the page does not offer them, but shows one that is set in .env instead of hiding it.
export const PROVIDERS = ["none", "claude", "anthropic-api"] as const;
export type Provider = (typeof PROVIDERS)[number];

export const OWN_KEYS: Record<Provider, readonly string[]> = {
  none: [],
  claude: ["AI_CLAUDE_BIN", "AI_CLAUDE_MODEL", "AI_CLAUDE_TIMEOUT_S"],
  "anthropic-api": ["ANTHROPIC_API_KEY", "AI_ANTHROPIC_MODEL", "AI_ANTHROPIC_TIMEOUT_S"],
};

export function isOffered(value: string): value is Provider {
  return (PROVIDERS as readonly string[]).includes(value);
}

// "" or "NONE" mean none, as the code reads them.
export function providerOf(value: string | undefined | null): string {
  const v = (value ?? "").trim().toLowerCase();
  return v === "" ? "none" : v;
}
