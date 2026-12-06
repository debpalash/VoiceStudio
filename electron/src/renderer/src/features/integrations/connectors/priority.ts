/**
 * The 50 integrations shown first, in order. Slugs are `integrationSlug(name)`.
 * Every slug here must resolve to a visible directory entry (a test enforces
 * it). The first ten feed the title-bar Connect menu; the first is its default.
 */
export const TOP_INTEGRATIONS = [
  'claude',
  'claude-code',
  'chatgpt',
  'cursor',
  'vs-code',
  'codex-cli',
  'gemini-cli',
  'windsurf',
  'n8n',
  'dify',
  'zed',
  'cline',
  'roo-code',
  'kilo-code',
  'continue',
  'goose',
  'opencode',
  'amp',
  'warp',
  'jetbrains-ai-assistant',
  'kiro',
  'augment-code',
  'trae',
  'lm-studio',
  'open-webui',
  'librechat',
  'cherry-studio',
  'msty',
  'jan',
  'le-chat',
  'gemini',
  'github-copilot-cli',
  'perplexity',
  'flowise',
  'langflow',
  'langchain',
  'langgraph',
  'crewai',
  'openai-agents',
  'vercel-ai-sdk',
  'mastra',
  'pydantic-ai',
  'google-adk',
  'microsoft-copilot-studio',
  'zapier',
  'make',
  'pipedream',
  'activepieces',
  'raycast',
  'model-context-protocol',
] as const;

/** The Connect menu's default and its dropdown. */
export const CONNECT_MENU_DEFAULT = TOP_INTEGRATIONS[0];
export const CONNECT_MENU_ITEMS = TOP_INTEGRATIONS.slice(0, 10);

const rank = new Map<string, number>(TOP_INTEGRATIONS.map((slug, index) => [slug, index + 1]));

/** 1-based rank among the top 50, or undefined. */
export function integrationPriority(slug: string): number | undefined {
  return rank.get(slug);
}
