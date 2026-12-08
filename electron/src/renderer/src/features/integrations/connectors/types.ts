import type { IntegrationCategory } from '../integration-categories';
import type { IntegrationCapability, SetupBlock, SetupText } from '../setup-registry';

/**
 * What a `custom` renderer returns: copyable values plus translated prose.
 * Walkthrough wording never goes into `text`; it is an i18n key in `steps`
 * or `notes`, so it follows the app language.
 */
export interface RenderedSetup {
  text: string;
  steps?: readonly SetupText[];
  notes?: readonly SetupText[];
}

/**
 * What a connector's setup snippet is built from. Every shape is rendered by
 * `connectorSetup` (./build.ts) for the current backend address, so snippets
 * stay credential-free and follow the same remote-auth policy as mcp-setup.ts.
 */
export type ConnectorShape =
  /**
   * A JSON config file holding MCP servers under `root`, speaking Streamable
   * HTTP natively: `{ [root]: { voicestudio: { type?, [urlKey]: url, headers } } }`.
   */
  | {
      kind: 'mcpJson';
      /** Path shown to the user, e.g. `~/.codeium/windsurf/mcp_config.json`. */
      file: string;
      /** Top-level key that holds servers: `mcpServers`, `servers`, `context_servers`... */
      root: string;
      /** Field the client reads the server URL from. Default `url`. */
      urlKey?: 'url' | 'serverUrl' | 'httpUrl' | 'uri';
      /** Value for a `type` field when the client requires one (`http`, `streamable-http`...). */
      type?: string;
      /** How the client interpolates environment variables in headers. Default `${VAR}`. */
      envSyntax?: 'plain' | 'env-prefix';
    }
  /**
   * A client that only launches local (stdio) servers: bridge to VoiceStudio's
   * HTTP endpoint with `npx -y mcp-remote` (needs Node.js). Rendered as
   * `{ [root]: { voicestudio: { command: 'npx', args: [...] } } }`.
   */
  | { kind: 'mcpRemote'; file: string; root?: string }
  /**
   * A hosted app whose MCP connectors are added in its settings UI and are
   * called from the vendor's servers (ChatGPT, claude.ai custom connectors...).
   * Rendered as the connector URL plus a hint that the backend must be
   * reachable over public HTTPS with an API key.
   */
  | { kind: 'mcpUi' }
  /**
   * A workflow or app platform that calls VoiceStudio's OpenAI-compatible
   * speech API from an HTTP step. Rendered as base URL + speech curl.
   */
  | { kind: 'httpApi' }
  /**
   * Anything else (SDK code, YAML config, CLI command). `render` receives the
   * resolved endpoints; return null when the backend URL is unusable.
   */
  | {
      kind: 'custom';
      language: SetupBlock['language'];
      /** Shown as "Merge this configuration into {{file}}" when set. */
      file?: string;
      /**
       * The client cannot send VoiceStudio's API key (no header or token
       * field). For a backend that needs one (remote https) the setup is
       * withheld with an explanation instead of a config that cannot connect.
       */
      keyless?: true;
      render: (ctx: ConnectorContext) => string | RenderedSetup | null;
    };

/** Resolved endpoints handed to `custom` renderers. */
export interface ConnectorContext {
  /** `https://host:port/mcp/` - the Streamable HTTP MCP endpoint. */
  mcpUrl: string;
  /** `https://host:port` - the backend base, no trailing slash. */
  baseUrl: string;
  /** `https://host:port/v1` - the OpenAI-compatible API base. */
  apiBase: string;
  /** The connector's slug, sent as the MCP client id header value. */
  clientId: string;
  /** Header name for the client id. */
  clientIdHeader: string;
  /**
   * `bearer`: remote https, reference `$OMNIVOICE_API_KEY` from the user's
   * environment (never a literal key). `none`: loopback. `insecure`: remote
   * plain http, export no key at all.
   */
  auth: 'none' | 'bearer' | 'insecure';
  /** `OMNIVOICE_API_KEY` */
  apiKeyEnv: string;
}

/**
 * One directory connector. Adding an entry here gives it a card, a detail page
 * and copyable setup; it must therefore be a real, verified way to use
 * VoiceStudio with that product.
 */
export interface ConnectorEntry {
  /** Display name. The slug is `integrationSlug(name)`. */
  name: string;
  /** Official product website (https). */
  url: string;
  category: IntegrationCategory;
  /** Bundled real brand mark (import from '@shared/assets/integrations/...'). Never the generic placeholder. */
  logo: string;
  /** Official documentation proving the MCP / HTTP support this entry relies on (https). */
  docs: string;
  capabilities: readonly IntegrationCapability[];
  shape: ConnectorShape;
}
