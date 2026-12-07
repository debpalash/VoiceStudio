import aiderCeLogo from "@shared/assets/integrations/aider-ce.svg";
import amazonQDeveloperLogo from "@shared/assets/integrations/amazon-q-developer.ico";
import ampLogo from "@shared/assets/integrations/amp.svg";
import gptmeLogo from "@shared/assets/integrations/gptme.png";
import androidStudioLogo from "@shared/assets/integrations/android-studio.svg";
import auggieCliLogo from "@shared/assets/integrations/auggie-cli.svg";
import augmentCodeLogo from "@shared/assets/integrations/augment-code.svg";
import autohandCodeCliLogo from "@shared/assets/integrations/autohand-code-cli.svg";
import base44Logo from "@shared/assets/integrations/base44.png";
import boltNewLogo from "@shared/assets/integrations/bolt-new.svg";
import clineCliLogo from "@shared/assets/integrations/cline-cli.svg";
import clineLogo from "@shared/assets/integrations/cline.svg";
import codebuddyLogo from "@shared/assets/integrations/codebuddy.svg";
import codegptLogo from "@shared/assets/integrations/codegpt.png";
import continueLogo from "@shared/assets/integrations/continue.png";
import crushLogo from "@shared/assets/integrations/crush.png";
import deepagentsCliLogo from "@shared/assets/integrations/deepagents-cli.svg";
import devinCliLogo from "@shared/assets/integrations/devin-cli.svg";
import devinLogo from "@shared/assets/integrations/devin.svg";
import emacsMcpElLogo from "@shared/assets/integrations/emacs-mcp-el.svg";
import factoryDroidLogo from "@shared/assets/integrations/factory-droid.svg";
import firebaseStudioLogo from "@shared/assets/integrations/firebase-studio.svg";
import geminiCliLogo from "@shared/assets/integrations/gemini-cli.svg";
import geminiCodeAssistLogo from "@shared/assets/integrations/gemini-code-assist.svg";
import githubCopilotCliLogo from "@shared/assets/integrations/github-copilot-cli.svg";
import githubCopilotCodingAgentLogo from "@shared/assets/integrations/github-copilot-coding-agent.svg";
import githubCopilotForEclipseLogo from "@shared/assets/integrations/github-copilot-for-eclipse.svg";
import githubCopilotForJetbrainsIdesLogo from "@shared/assets/integrations/github-copilot-for-jetbrains-ides.svg";
import githubCopilotForXcodeLogo from "@shared/assets/integrations/github-copilot-for-xcode.svg";
import googleAntigravityLogo from "@shared/assets/integrations/google-antigravity.svg";
import gooseLogo from "@shared/assets/integrations/goose.png";
import grokBuildLogo from "@shared/assets/integrations/grok-build.svg";
import hermesAgentLogo from "@shared/assets/integrations/hermes-agent.png";
import jetbrainsAiAssistantLogo from "@shared/assets/integrations/jetbrains-ai-assistant.svg";
import jetbrainsAirLogo from "@shared/assets/integrations/jetbrains-air.svg";
import junieLogo from "@shared/assets/integrations/junie.svg";
import kiloCodeLogo from "@shared/assets/integrations/kilo-code.svg";
import kimiCliLogo from "@shared/assets/integrations/kimi-cli.ico";
import kiroCliLogo from "@shared/assets/integrations/kiro-cli.svg";
import kiroLogo from "@shared/assets/integrations/kiro.svg";
import lovableLogo from "@shared/assets/integrations/lovable.svg";
import mistralVibeLogo from "@shared/assets/integrations/mistral-vibe.ico";
import nanocoderLogo from "@shared/assets/integrations/nanocoder.png";
import neovimMcphubNvimLogo from "@shared/assets/integrations/neovim-mcphub-nvim.svg";
import openInterpreterLogo from "@shared/assets/integrations/open-interpreter.svg";
import openclawLogo from "@shared/assets/integrations/openclaw.svg";
import opencodeLogo from "@shared/assets/integrations/opencode.svg";
import openhandsLogo from "@shared/assets/integrations/openhands.svg";
import piCodingAgentLogo from "@shared/assets/integrations/pi-coding-agent.svg";
import pochiLogo from "@shared/assets/integrations/pochi.ico";
import positAssistantLogo from "@shared/assets/integrations/posit-assistant.svg";
import qoderLogo from "@shared/assets/integrations/qoder.png";
import qwenCodeLogo from "@shared/assets/integrations/qwen-code.ico";
import replitAgentLogo from "@shared/assets/integrations/replit-agent.svg";
import rooCodeLogo from "@shared/assets/integrations/roo-code.png";
import rovoDevCliLogo from "@shared/assets/integrations/rovo-dev-cli.svg";
import tabnineLogo from "@shared/assets/integrations/tabnine.png";
import tongyiLingmaLogo from "@shared/assets/integrations/tongyi-lingma.svg";
import traeLogo from "@shared/assets/integrations/trae.png";
import v0Logo from "@shared/assets/integrations/v0.svg";
import visualStudioLogo from "@shared/assets/integrations/visual-studio.ico";
import vsCodeLogo from "@shared/assets/integrations/vs-code.png";
import warpLogo from "@shared/assets/integrations/warp.svg";
import windsurfLogo from "@shared/assets/integrations/windsurf.svg";
import zedLogo from "@shared/assets/integrations/zed.svg";
import type { ConnectorContext, ConnectorEntry, ConnectorShape } from "./types";

/** Owned by one workstream; see ./README.md for the rules every entry follows. */

type Headers = Record<string, string>;

/**
 * Client-id header, plus a bearer header for remote https backends. `ref` is how
 * the client writes an environment reference; clients whose docs do not describe
 * interpolation get a visible placeholder to replace instead of a literal key.
 */
function headersFor(ctx: ConnectorContext, ref: string): Headers {
  return {
    [ctx.clientIdHeader]: ctx.clientId,
    ...(ctx.auth === "bearer" ? { Authorization: `Bearer ${ref}` } : {}),
  };
}

const placeholder = (ctx: ConnectorContext) => `<${ctx.apiKeyEnv}>`;
const dollarBrace = (ctx: ConnectorContext) => `\${${ctx.apiKeyEnv}}`;
const json = (value: unknown) => JSON.stringify(value, null, 2);
const q = (value: string) => JSON.stringify(value);

function tomlHeaders(headers: Headers): string {
  return `{ ${Object.entries(headers)
    .map(([key, value]) => `${q(key)} = ${q(value)}`)
    .join(", ")} }`;
}

/**
 * Clients whose docs show only a `url` entry (no `headers`) for HTTP servers:
 * loopback gets the plain URL, anything that needs a header goes through
 * `npx mcp-remote`, which every stdio-capable client can launch.
 */
function hybrid(file: string, root: string): ConnectorShape {
  return {
    kind: "custom",
    language: "json",
    file,
    render: (ctx) => {
      if (ctx.auth === "none")
        return json({ [root]: { voicestudio: { url: ctx.mcpUrl } } });
      const args = [
        "-y",
        "mcp-remote",
        ctx.mcpUrl,
        "--header",
        `${ctx.clientIdHeader}:${ctx.clientId}`,
      ];
      if (ctx.auth === "insecure") args.push("--allow-http");
      if (ctx.auth === "bearer")
        args.push("--header", "Authorization:Bearer ${AUTH_HEADER_TOKEN}");
      return json({
        [root]: {
          voicestudio: {
            command: "npx",
            args,
            ...(ctx.auth === "bearer"
              ? { env: { AUTH_HEADER_TOKEN: placeholder(ctx) } }
              : {}),
          },
        },
      });
    },
  };
}

const continueShape: ConnectorShape = {
  kind: "custom",
  language: "yaml",
  file: ".continue/mcpServers/voicestudio.yaml",
  render: (ctx) =>
    [
      "name: VoiceStudio",
      "version: 0.0.1",
      "schema: v1",
      "mcpServers:",
      "  - name: VoiceStudio",
      "    type: streamable-http",
      `    url: ${q(ctx.mcpUrl)}`,
      "    requestOptions:",
      "      headers:",
      ...Object.entries(headersFor(ctx, placeholder(ctx))).map(
        ([k, v]) => `        ${k}: ${q(v)}`,
      ),
      "",
    ].join("\n"),
};

const gooseShape: ConnectorShape = {
  kind: "custom",
  language: "yaml",
  file: "~/.config/goose/config.yaml",
  render: (ctx) =>
    [
      "extensions:",
      "  voicestudio:",
      "    name: VoiceStudio",
      "    type: streamable_http",
      "    enabled: true",
      `    uri: ${q(ctx.mcpUrl)}`,
      "    headers:",
      ...Object.entries(headersFor(ctx, placeholder(ctx))).map(
        ([k, v]) => `      ${k}: ${q(v)}`,
      ),
      "    timeout: 300",
      "",
    ].join("\n"),
};

const opencodeShape: ConnectorShape = {
  kind: "custom",
  language: "json",
  file: "opencode.jsonc (project) or ~/.config/opencode/opencode.json",
  render: (ctx) =>
    json({
      mcp: {
        servers: {
          voicestudio: {
            type: "remote",
            url: ctx.mcpUrl,
            headers: headersFor(ctx, `{env:${ctx.apiKeyEnv}}`),
          },
        },
      },
    }),
};

const tabnineShape: ConnectorShape = {
  kind: "custom",
  language: "json",
  file: "~/.tabnine/mcp_servers.json",
  render: (ctx) =>
    json({
      mcpServers: {
        voicestudio: {
          url: ctx.mcpUrl,
          requestInit: { headers: headersFor(ctx, dollarBrace(ctx)) },
        },
      },
    }),
};

const rovoShape: ConnectorShape = {
  kind: "custom",
  language: "json",
  file: "~/.rovodev/mcp.json (acli rovodev mcp)",
  render: (ctx) =>
    json({
      mcpServers: {
        voicestudio: {
          transport: "http",
          url: ctx.mcpUrl,
          headers: headersFor(ctx, dollarBrace(ctx)),
        },
      },
    }),
};

const hermesShape: ConnectorShape = {
  kind: "custom",
  language: "yaml",
  file: "~/.hermes/config.yaml",
  render: (ctx) =>
    [
      "mcp_servers:",
      "  voicestudio:",
      `    url: ${q(ctx.mcpUrl)}`,
      "    headers:",
      ...Object.entries(headersFor(ctx, dollarBrace(ctx))).map(
        ([k, v]) => `      ${k}: ${q(v)}`,
      ),
      "",
    ].join("\n"),
};

const openClawShape: ConnectorShape = {
  kind: "custom",
  language: "json",
  file: "your OpenClaw config (or: openclaw mcp set voicestudio ...)",
  render: (ctx) =>
    json({
      mcp: {
        servers: {
          voicestudio: {
            url: ctx.mcpUrl,
            transport: "streamable-http",
            headers: headersFor(ctx, dollarBrace(ctx)),
          },
        },
      },
    }),
};

const grokShape: ConnectorShape = {
  kind: "custom",
  language: "toml",
  file: "~/.grok/config.toml (or .grok/config.toml)",
  render: (ctx) =>
    [
      "[mcp_servers.voicestudio]",
      `url = ${q(ctx.mcpUrl)}`,
      `headers = ${tomlHeaders(headersFor(ctx, dollarBrace(ctx)))}`,
      "",
    ].join("\n"),
};

const openInterpreterShape: ConnectorShape = {
  kind: "custom",
  language: "toml",
  file: "~/.openinterpreter/config.toml",
  render: (ctx) =>
    [
      "[mcp_servers.voicestudio]",
      `url = ${q(ctx.mcpUrl)}`,
      `http_headers = ${tomlHeaders({ [ctx.clientIdHeader]: ctx.clientId })}`,
      ...(ctx.auth === "bearer"
        ? [`bearer_token_env_var = ${q(ctx.apiKeyEnv)}`]
        : []),
      "",
    ].join("\n"),
};

const vibeShape: ConnectorShape = {
  kind: "custom",
  language: "toml",
  file: "~/.vibe/config.toml",
  render: (ctx) =>
    [
      "[[mcp_servers]]",
      'name = "voicestudio"',
      'transport = "streamable-http"',
      `url = ${q(ctx.mcpUrl)}`,
      `headers = ${tomlHeaders(headersFor(ctx, placeholder(ctx)))}`,
      "",
    ].join("\n"),
};

const openHandsShape: ConnectorShape = {
  kind: "custom",
  language: "text",
  render: (ctx) =>
    [
      "Customize > MCP Servers > Add custom server",
      "Type: SHTTP",
      `URL: ${ctx.mcpUrl}`,
      "Authentication: Header",
      `${ctx.clientIdHeader}=${ctx.clientId}`,
      ...(ctx.auth === "bearer"
        ? [`Authorization=Bearer ${placeholder(ctx)}`]
        : []),
      "",
    ].join("\n"),
};

/** GitHub Copilot's JetBrains, Eclipse and Xcode plugins: `servers`, headers under `requestInit`. */
function copilotIde(file: string): ConnectorShape {
  return {
    kind: "custom",
    language: "json",
    file,
    render: (ctx) =>
      json({
        servers: {
          voicestudio: {
            url: ctx.mcpUrl,
            requestInit: { headers: headersFor(ctx, placeholder(ctx)) },
          },
        },
      }),
  };
}

const devinCliShape: ConnectorShape = {
  kind: "custom",
  language: "json",
  file: "~/.config/devin/mcp_config.json (or .devin/mcp_config.json)",
  render: (ctx) =>
    json({
      mcpServers: {
        voicestudio: {
          url: ctx.mcpUrl,
          transport: "http",
          headers: headersFor(ctx, placeholder(ctx)),
        },
      },
    }),
};

const nanocoderShape: ConnectorShape = {
  kind: "custom",
  language: "json",
  file: ".mcp.json (project) or nanocoder's global config folder",
  render: (ctx) =>
    json({
      mcpServers: {
        voicestudio: {
          transport: "http",
          url: ctx.mcpUrl,
          headers: headersFor(ctx, dollarBrace(ctx)),
        },
      },
    }),
};

const autohandShape: ConnectorShape = {
  kind: "custom",
  language: "json",
  file: "~/.autohand/config.json",
  render: (ctx) =>
    json({
      mcp: {
        servers: [
          {
            name: "voicestudio",
            transport: "http",
            url: ctx.mcpUrl,
            headers: headersFor(ctx, placeholder(ctx)),
          },
        ],
      },
    }),
};

const positShape: ConnectorShape = {
  kind: "custom",
  language: "json",
  file: "~/.posit/assistant/settings.json (or .posit/assistant/settings.json)",
  render: (ctx) =>
    json({
      mcpServers: {
        voicestudio: {
          type: "remote",
          transport: "http",
          url: ctx.mcpUrl,
          headers: headersFor(ctx, `{env:${ctx.apiKeyEnv}}`),
        },
      },
    }),
};

const cecliShape: ConnectorShape = {
  kind: "custom",
  language: "json",
  file: "mcp.json (cecli --mcp-servers-file mcp.json)",
  render: (ctx) =>
    json({
      mcpServers: {
        voicestudio: {
          transport: "http",
          url: ctx.mcpUrl,
          headers: headersFor(ctx, placeholder(ctx)),
        },
      },
    }),
};

/** mcp.el only documents stdio and SSE servers, so VoiceStudio is bridged with mcp-remote. */
const emacsShape: ConnectorShape = {
  kind: "custom",
  language: "text",
  file: "your Emacs init (mcp-hub-servers)",
  render: (ctx) => {
    const args = [
      "-y",
      "mcp-remote",
      ctx.mcpUrl,
      "--header",
      `${ctx.clientIdHeader}:${ctx.clientId}`,
    ];
    if (ctx.auth === "insecure") args.push("--allow-http");
    if (ctx.auth === "bearer")
      args.push("--header", "Authorization:Bearer ${AUTH_HEADER_TOKEN}");
    return [
      "(setq mcp-hub-servers",
      '      \'(("voicestudio"',
      '         :command "npx"',
      `         :args (${args.map(q).join(" ")})`,
      ...(ctx.auth === "bearer"
        ? [`         :env (:AUTH_HEADER_TOKEN ${q(placeholder(ctx))})`]
        : []),
      "         )))",
      "",
    ].join("\n");
  },
};

export const CODING_CONNECTORS: ConnectorEntry[] = [
  {
    name: "VS Code",
    url: "https://code.visualstudio.com",
    category: "coding",
    logo: vsCodeLogo,
    docs: "https://code.visualstudio.com/docs/agents/reference/mcp-configuration",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: ".vscode/mcp.json",
      root: "servers",
      type: "http",
      envSyntax: "env-prefix",
    },
  },
  {
    name: "Gemini CLI",
    url: "https://geminicli.com",
    category: "coding",
    logo: geminiCliLogo,
    docs: "https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/mcp-server.md",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.gemini/settings.json",
      root: "mcpServers",
      urlKey: "httpUrl",
    },
  },
  {
    name: "Windsurf",
    url: "https://windsurf.com",
    category: "coding",
    logo: windsurfLogo,
    docs: "https://docs.windsurf.com/windsurf/cascade/mcp",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.codeium/windsurf/mcp_config.json",
      root: "mcpServers",
      urlKey: "serverUrl",
      envSyntax: "env-prefix",
    },
  },
  {
    name: "Zed",
    url: "https://zed.dev",
    category: "coding",
    logo: zedLogo,
    docs: "https://zed.dev/docs/ai/mcp",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "settings.json (zed: open settings file)",
      root: "context_servers",
    },
  },
  {
    name: "Cline",
    url: "https://cline.bot",
    category: "coding",
    logo: clineLogo,
    docs: "https://docs.cline.bot/mcp/configuring-mcp-servers",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "cline_mcp_settings.json (Cline panel > MCP Servers > Configure)",
      root: "mcpServers",
      type: "streamableHttp",
    },
  },
  {
    name: "Roo Code",
    url: "https://roocode.com",
    category: "coding",
    logo: rooCodeLogo,
    docs: "https://docs.roocode.com/features/mcp/using-mcp-in-roo",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: ".roo/mcp.json",
      root: "mcpServers",
      type: "streamable-http",
    },
  },
  {
    name: "Kilo Code",
    url: "https://kilo.ai",
    category: "coding",
    logo: kiloCodeLogo,
    docs: "https://kilo.ai/docs/automate/mcp/using-in-kilo-code",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.config/kilo/kilo.json",
      root: "mcp",
      type: "remote",
    },
  },
  {
    name: "Continue",
    url: "https://continue.dev",
    category: "coding",
    logo: continueLogo,
    docs: "https://docs.continue.dev/customize/deep-dives/mcp",
    capabilities: ["mcp"],
    shape: continueShape,
  },
  {
    name: "Goose",
    url: "https://goose-docs.ai",
    category: "coding",
    logo: gooseLogo,
    docs: "https://goose-docs.ai/docs/getting-started/using-extensions",
    capabilities: ["mcp"],
    shape: gooseShape,
  },
  {
    name: "OpenCode",
    url: "https://opencode.ai",
    category: "coding",
    logo: opencodeLogo,
    docs: "https://opencode.ai/docs/mcp-servers/",
    capabilities: ["mcp"],
    shape: opencodeShape,
  },
  {
    name: "Amp",
    url: "https://ampcode.com",
    category: "coding",
    logo: ampLogo,
    docs: "https://ampcode.com/docs/customize/mcp",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.config/amp/settings.json",
      root: "amp.mcpServers",
    },
  },
  {
    name: "Warp",
    url: "https://www.warp.dev",
    category: "coding",
    logo: warpLogo,
    docs: "https://docs.warp.dev/agent-platform/capabilities/mcp",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "Warp > Settings > Agents > MCP servers > + Add",
      root: "mcpServers",
    },
  },
  {
    name: "JetBrains AI Assistant",
    url: "https://www.jetbrains.com/ai-assistant/",
    category: "coding",
    logo: jetbrainsAiAssistantLogo,
    docs: "https://www.jetbrains.com/help/ai-assistant/configure-an-mcp-server.html",
    capabilities: ["mcp"],
    shape: hybrid(
      "Settings | Tools | AI Assistant | Model Context Protocol (MCP)",
      "mcpServers",
    ),
  },
  {
    name: "Kiro",
    url: "https://kiro.dev",
    category: "coding",
    logo: kiroLogo,
    docs: "https://kiro.dev/docs/mcp/configuration/",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: ".kiro/settings/mcp.json",
      root: "mcpServers",
    },
  },
  {
    name: "Augment Code",
    url: "https://www.augmentcode.com",
    category: "coding",
    logo: augmentCodeLogo,
    docs: "https://docs.augmentcode.com/cli/integrations",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.augment/settings.json",
      root: "mcpServers",
      type: "http",
    },
  },
  {
    name: "Trae",
    url: "https://www.trae.ai",
    category: "coding",
    logo: traeLogo,
    docs: "https://docs.trae.ai/ide/add-mcp-servers",
    capabilities: ["mcp"],
    shape: { kind: "mcpJson", file: ".trae/mcp.json", root: "mcpServers" },
  },
  {
    name: "GitHub Copilot CLI",
    url: "https://github.com/features/copilot/cli",
    category: "coding",
    logo: githubCopilotCliLogo,
    docs: "https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.copilot/mcp-config.json",
      root: "mcpServers",
      type: "http",
    },
  },
  {
    name: "GitHub Copilot coding agent",
    url: "https://github.com/features/copilot",
    category: "coding",
    logo: githubCopilotCodingAgentLogo,
    docs: "https://docs.github.com/en/copilot/how-tos/use-copilot-agents/coding-agent/extend-coding-agent-with-mcp",
    capabilities: ["mcp"],
    shape: { kind: "mcpUi" },
  },
  {
    name: "Visual Studio",
    url: "https://visualstudio.microsoft.com",
    category: "coding",
    logo: visualStudioLogo,
    docs: "https://learn.microsoft.com/en-us/visualstudio/ide/mcp-servers",
    capabilities: ["mcp"],
    shape: hybrid("%USERPROFILE%\\\\.mcp.json", "servers"),
  },
  {
    name: "Android Studio",
    url: "https://developer.android.com/studio",
    category: "coding",
    logo: androidStudioLogo,
    docs: "https://developer.android.com/studio/gemini/add-mcp-server",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "Settings > Tools > AI > MCP Servers > Add via JSON",
      root: "mcpServers",
      urlKey: "httpUrl",
    },
  },
  {
    name: "Neovim (mcphub.nvim)",
    url: "https://github.com/ravitemer/mcphub.nvim",
    category: "coding",
    logo: neovimMcphubNvimLogo,
    docs: "https://ravitemer.github.io/mcphub.nvim/mcp/servers_json.html",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.config/mcphub/servers.json",
      root: "mcpServers",
      envSyntax: "env-prefix",
    },
  },
  {
    name: "Tabnine",
    url: "https://www.tabnine.com",
    category: "coding",
    logo: tabnineLogo,
    docs: "https://docs.tabnine.com/main/getting-started/tabnine-agent/mcp-intro-and-setup",
    capabilities: ["mcp"],
    shape: tabnineShape,
  },
  {
    name: "Factory Droid",
    url: "https://factory.ai",
    category: "coding",
    logo: factoryDroidLogo,
    docs: "https://docs.factory.com/cli/configuration/mcp",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.factory/mcp.json",
      root: "mcpServers",
      type: "http",
    },
  },
  {
    name: "Crush",
    url: "https://charm.land/crush",
    category: "coding",
    logo: crushLogo,
    docs: "https://crush.charm.land/integrations/mcps",
    capabilities: ["mcp"],
    shape: { kind: "mcpJson", file: "crush.json", root: "mcp", type: "http" },
  },
  {
    name: "Qwen Code",
    url: "https://qwenlm.github.io/qwen-code-docs/",
    category: "coding",
    logo: qwenCodeLogo,
    docs: "https://qwenlm.github.io/qwen-code-docs/en/users/features/mcp/",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.qwen/settings.json",
      root: "mcpServers",
      urlKey: "httpUrl",
    },
  },
  {
    name: "OpenHands",
    url: "https://openhands.dev",
    category: "coding",
    logo: openhandsLogo,
    docs: "https://docs.openhands.dev/openhands/usage/settings/mcp-settings",
    capabilities: ["mcp"],
    shape: openHandsShape,
  },
  {
    name: "Devin",
    url: "https://devin.ai",
    category: "coding",
    logo: devinLogo,
    docs: "https://docs.devin.ai/work-with-devin/mcp",
    capabilities: ["mcp"],
    shape: { kind: "mcpUi" },
  },
  {
    name: "Junie",
    url: "https://www.jetbrains.com/junie/",
    category: "coding",
    logo: junieLogo,
    docs: "https://junie.jetbrains.com/docs/junie-cli-mcp-configuration.html",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.junie/mcp/mcp.json",
      root: "mcpServers",
    },
  },
  {
    name: "Bolt",
    url: "https://bolt.new",
    category: "coding",
    logo: boltNewLogo,
    docs: "https://support.bolt.new/building/using-bolt/connect-mcp",
    capabilities: ["mcp"],
    shape: { kind: "mcpUi" },
  },
  {
    name: "Lovable",
    url: "https://lovable.dev",
    category: "coding",
    logo: lovableLogo,
    docs: "https://docs.lovable.dev/integrations/custom-mcp",
    capabilities: ["mcp"],
    shape: { kind: "mcpUi" },
  },
  {
    name: "Replit Agent",
    url: "https://replit.com",
    category: "coding",
    logo: replitAgentLogo,
    docs: "https://docs.replit.com/build/connect-via-mcp",
    capabilities: ["mcp"],
    shape: { kind: "mcpUi" },
  },
  {
    name: "Google Antigravity",
    url: "https://antigravity.google",
    category: "coding",
    logo: googleAntigravityLogo,
    docs: "https://antigravity.google/docs/mcp",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.gemini/config/mcp_config.json",
      root: "mcpServers",
      urlKey: "serverUrl",
    },
  },
  {
    name: "Gemini Code Assist",
    url: "https://codeassist.google",
    category: "coding",
    logo: geminiCodeAssistLogo,
    docs: "https://docs.cloud.google.com/gemini/docs/codeassist/use-agentic-chat-pair-programmer",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.gemini/settings.json",
      root: "mcpServers",
      urlKey: "httpUrl",
    },
  },
  {
    name: "Firebase Studio",
    url: "https://firebase.google.com/docs/studio",
    category: "coding",
    logo: firebaseStudioLogo,
    docs: "https://firebase.google.com/docs/studio/mcp-servers",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: ".idx/mcp.json",
      root: "mcpServers",
      envSyntax: "env-prefix",
    },
  },
  {
    name: "Kiro CLI",
    url: "https://kiro.dev",
    category: "coding",
    logo: kiroCliLogo,
    docs: "https://kiro.dev/docs/mcp/configuration/",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.kiro/settings/mcp.json",
      root: "mcpServers",
    },
  },
  {
    name: "Auggie CLI",
    url: "https://www.augmentcode.com",
    category: "coding",
    logo: auggieCliLogo,
    docs: "https://docs.augmentcode.com/cli/integrations",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.augment/settings.json",
      root: "mcpServers",
      type: "http",
    },
  },
  {
    name: "Cline CLI",
    url: "https://cline.bot",
    category: "coding",
    logo: clineCliLogo,
    docs: "https://docs.cline.bot/mcp/configuring-mcp-servers",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.cline/data/settings/cline_mcp_settings.json",
      root: "mcpServers",
      type: "streamableHttp",
    },
  },
  {
    name: "Mistral Vibe",
    url: "https://mistral.ai",
    category: "coding",
    logo: mistralVibeLogo,
    docs: "https://docs.mistral.ai/vibe/code/cli/mcp-servers",
    capabilities: ["mcp"],
    shape: vibeShape,
  },
  {
    name: "Kimi CLI",
    url: "https://www.kimi.com/code",
    category: "coding",
    logo: kimiCliLogo,
    docs: "https://moonshotai.github.io/kimi-cli/en/customization/mcp.html",
    capabilities: ["mcp"],
    shape: { kind: "mcpJson", file: "~/.kimi/mcp.json", root: "mcpServers" },
  },
  {
    name: "Rovo Dev CLI",
    url: "https://www.atlassian.com/software/rovo-dev",
    category: "coding",
    logo: rovoDevCliLogo,
    docs: "https://support.atlassian.com/rovo/docs/connect-to-an-mcp-server-in-rovo-dev-cli/",
    capabilities: ["mcp"],
    shape: rovoShape,
  },
  {
    name: "CodeBuddy",
    url: "https://www.codebuddy.cn",
    category: "coding",
    logo: codebuddyLogo,
    docs: "https://www.codebuddy.cn/docs/cli/mcp",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.codebuddy/.mcp.json",
      root: "mcpServers",
      type: "http",
    },
  },
  {
    name: "JetBrains Air",
    url: "https://www.jetbrains.com/air/",
    category: "coding",
    logo: jetbrainsAirLogo,
    docs: "https://www.jetbrains.com/help/air/air-in-ides-extend-agent-capabilities.html",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.jetbrains/mcp/mcp.json",
      root: "mcpServers",
    },
  },
  {
    name: "Qoder CLI",
    url: "https://qoder.com",
    category: "coding",
    logo: qoderLogo,
    docs: "https://docs.qoder.com/cli/mcp-reference",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.qoder/settings.json",
      root: "mcpServers",
      type: "http",
    },
  },
  {
    name: "Pochi",
    url: "https://getpochi.com",
    category: "coding",
    logo: pochiLogo,
    docs: "https://docs.getpochi.com/mcp/",
    capabilities: ["mcp"],
    shape: { kind: "mcpJson", file: "~/.pochi/config.jsonc", root: "mcp" },
  },
  {
    name: "DeepAgents CLI",
    url: "https://docs.langchain.com/oss/deepagents/overview",
    category: "coding",
    logo: deepagentsCliLogo,
    docs: "https://docs.langchain.com/oss/deepagents/code/mcp-tools",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.deepagents/.mcp.json",
      root: "mcpServers",
      type: "http",
    },
  },
  {
    name: "Hermes Agent",
    url: "https://hermes-agent.nousresearch.com",
    category: "coding",
    logo: hermesAgentLogo,
    docs: "https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp",
    capabilities: ["mcp"],
    shape: hermesShape,
  },
  {
    name: "OpenClaw",
    url: "https://openclaw.ai",
    category: "coding",
    logo: openclawLogo,
    docs: "https://docs.openclaw.ai/cli/mcp",
    capabilities: ["mcp"],
    shape: openClawShape,
  },
  {
    name: "Pi coding agent",
    url: "https://pi.dev",
    category: "coding",
    logo: piCodingAgentLogo,
    docs: "https://docs.pi.dev/latest/mcp",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpJson",
      file: "~/.pi/agent/mcp.json",
      root: "mcpServers",
    },
  },
  {
    name: "Grok Build",
    url: "https://x.ai/grok",
    category: "coding",
    logo: grokBuildLogo,
    docs: "https://docs.grok.com/build/features/mcp-servers",
    capabilities: ["mcp"],
    shape: grokShape,
  },
  {
    name: "Open Interpreter",
    url: "https://www.openinterpreter.com",
    category: "coding",
    logo: openInterpreterLogo,
    docs: "https://www.openinterpreter.com/docs/terminal/mcp",
    capabilities: ["mcp"],
    shape: openInterpreterShape,
  },
  {
    name: "GitHub Copilot for JetBrains IDEs",
    url: "https://github.com/features/copilot",
    category: "coding",
    logo: githubCopilotForJetbrainsIdesLogo,
    docs: "https://docs.github.com/en/copilot/how-tos/provide-context/use-mcp/extend-copilot-chat-with-mcp",
    capabilities: ["mcp"],
    shape: copilotIde(
      "Copilot Chat > Agent mode > Add MCP Tools (opens mcp.json)",
    ),
  },
  {
    name: "GitHub Copilot for Eclipse",
    url: "https://github.com/features/copilot",
    category: "coding",
    logo: githubCopilotForEclipseLogo,
    docs: "https://docs.github.com/en/copilot/how-tos/provide-context/use-mcp/extend-copilot-chat-with-mcp",
    capabilities: ["mcp"],
    shape: copilotIde(
      "Preferences > GitHub Copilot > MCP > Server Configurations",
    ),
  },
  {
    name: "GitHub Copilot for Xcode",
    url: "https://github.com/features/copilot",
    category: "coding",
    logo: githubCopilotForXcodeLogo,
    docs: "https://docs.github.com/en/copilot/how-tos/provide-context/use-mcp/extend-copilot-chat-with-mcp",
    capabilities: ["mcp"],
    shape: copilotIde("Copilot extension settings > MCP > Edit Config"),
  },
  {
    name: "Devin CLI",
    url: "https://devin.ai",
    category: "coding",
    logo: devinCliLogo,
    docs: "https://docs.devin.ai/cli/extensibility/mcp/configuration",
    capabilities: ["mcp"],
    shape: devinCliShape,
  },
  {
    name: "Nanocoder",
    url: "https://nanocollective.org",
    category: "coding",
    logo: nanocoderLogo,
    docs: "https://github.com/Nano-Collective/nanocoder/blob/main/docs/configuration/mcp-configuration.md",
    capabilities: ["mcp"],
    shape: nanocoderShape,
  },
  {
    name: "Autohand Code CLI",
    url: "https://autohand.ai",
    category: "coding",
    logo: autohandCodeCliLogo,
    docs: "https://docs.autohand.ai/working-with-autohand-code/mcp-servers",
    capabilities: ["mcp"],
    shape: autohandShape,
  },
  {
    name: "Posit Assistant",
    url: "https://assistant.posit.co",
    category: "coding",
    logo: positAssistantLogo,
    docs: "https://assistant.posit.co/docs/reference/mcp-servers",
    capabilities: ["mcp"],
    shape: positShape,
  },
  {
    name: "cecli",
    url: "https://cecli.dev",
    category: "coding",
    logo: aiderCeLogo,
    docs: "https://github.com/cecli-dev/cecli/blob/main/cecli/website/docs/config/mcp.md",
    capabilities: ["mcp"],
    shape: cecliShape,
  },
  {
    name: "v0",
    url: "https://v0.app",
    category: "coding",
    logo: v0Logo,
    docs: "https://v0.app/docs/MCP",
    capabilities: ["mcp"],
    shape: { kind: "mcpUi" },
  },
  {
    name: "Base44",
    url: "https://base44.com",
    category: "coding",
    logo: base44Logo,
    docs: "https://docs.base44.com/documentation/account-and-billing/setting-up-a-custom-mcp",
    capabilities: ["mcp"],
    shape: { kind: "mcpUi" },
  },
  {
    name: "Qoder",
    url: "https://qoder.com",
    category: "coding",
    logo: qoderLogo,
    docs: "https://docs.qoder.com/user-guide/chat/model-context-protocol",
    capabilities: ["mcp"],
    shape: hybrid("Qoder > Settings > MCP > My Servers > Add", "mcpServers"),
  },
  {
    name: "Tongyi Lingma",
    url: "https://lingma.aliyun.com",
    category: "coding",
    logo: tongyiLingmaLogo,
    docs: "https://help.aliyun.com/en/lingma/guide-for-using-mcp",
    capabilities: ["mcp"],
    shape: { kind: "mcpRemote", file: "Lingma > MCP > My Servers > Add" },
  },
  {
    name: "CodeGPT",
    url: "https://www.codegpt.co",
    category: "coding",
    logo: codegptLogo,
    docs: "https://docs.codegpt.co/docs/tutorial-features/mcp",
    capabilities: ["mcp"],
    shape: {
      kind: "mcpRemote",
      file: "CodeGPT > Settings > MCP Configuration > Open MCP Config File",
    },
  },
  {
    name: "Amazon Q Developer",
    url: "https://aws.amazon.com/q/developer/",
    category: "coding",
    logo: amazonQDeveloperLogo,
    docs: "https://docs.aws.amazon.com/amazonq/latest/qdeveloper-ug/mcp-ide.html",
    capabilities: ["mcp"],
    shape: { kind: "mcpRemote", file: "~/.aws/amazonq/mcp.json" },
  },
  {
    name: "Emacs (mcp.el)",
    url: "https://github.com/lizqwerscott/mcp.el",
    category: "coding",
    logo: emacsMcpElLogo,
    docs: "https://github.com/lizqwerscott/mcp.el",
    capabilities: ["mcp"],
    shape: emacsShape,
  },
  {
    name: "gptme",
    url: "https://gptme.org",
    category: "coding",
    logo: gptmeLogo,
    docs: "https://gptme.org/docs/mcp.html",
    capabilities: ["mcp"],
    shape: {
      kind: "custom",
      language: "toml",
      file: "~/.config/gptme/config.toml",
      render: (ctx) =>
        [
          "[mcp]",
          "enabled = true",
          "",
          "[[mcp.servers]]",
          'name = "voicestudio"',
          "enabled = true",
          `url = ${q(ctx.mcpUrl)}`,
          `headers = ${tomlHeaders(headersFor(ctx, placeholder(ctx)))}`,
          "",
        ].join("\n"),
    },
  },
];
