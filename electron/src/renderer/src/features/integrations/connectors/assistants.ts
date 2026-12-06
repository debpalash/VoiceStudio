import amazonQuickSuiteLogo from '@shared/assets/integrations/amazon-quick-suite.ico';
import anythingllmLogo from '@shared/assets/integrations/anythingllm.png';
import beeaiLogo from '@shared/assets/integrations/beeai.svg';
import boltaiLogo from '@shared/assets/integrations/boltai.png';
import chatboxLogo from '@shared/assets/integrations/chatbox.png';
import chatwiseLogo from '@shared/assets/integrations/chatwise.png';
import cherryStudioLogo from '@shared/assets/integrations/cherry-studio.png';
import claudeLogo from '@shared/assets/integrations/claude.svg';
import diveLogo from '@shared/assets/integrations/dive.png';
import fastAgentLogo from '@shared/assets/integrations/fast-agent.svg';
import fireworksLogo from '@shared/assets/integrations/fireworks-ai.ico';
import geminiLogo from '@shared/assets/integrations/googlegemini.svg';
import grokLogo from '@shared/assets/integrations/grok.ico';
import groqLogo from '@shared/assets/integrations/groq.ico';
import huggingfaceLogo from '@shared/assets/integrations/huggingface.svg';
import janLogo from '@shared/assets/integrations/jan.ico';
import leChatLogo from '@shared/assets/integrations/le-chat.ico';
import librechatLogo from '@shared/assets/integrations/librechat.ico';
import litellmLogo from '@shared/assets/integrations/litellm.ico';
import lmStudioLogo from '@shared/assets/integrations/lm-studio.ico';
import manusLogo from '@shared/assets/integrations/manus.png';
import mcpCliLogo from '@shared/assets/integrations/mcp-cli.svg';
import mindpalLogo from '@shared/assets/integrations/mindpal.ico';
import mstyLogo from '@shared/assets/integrations/msty.png';
import ollamaLogo from '@shared/assets/integrations/ollama.svg';
import openaiLogo from '@shared/assets/integrations/openai.svg';
import openWebuiLogo from '@shared/assets/integrations/open-webui.png';
import mcphostLogo from '@shared/assets/integrations/mcphost.png';
import onyxLogo from '@shared/assets/integrations/onyx.ico';
import perplexityLogo from '@shared/assets/integrations/perplexity.svg';
import raycastLogo from '@shared/assets/integrations/raycast.svg';
import typingMindLogo from '@shared/assets/integrations/typing-mind.ico';
import type { ConnectorContext, ConnectorEntry } from './types';

/** Request headers a client sends to VoiceStudio; the key is referenced, never inlined. */
function headerMap(ctx: ConnectorContext): Record<string, string> {
  return {
    [ctx.clientIdHeader]: ctx.clientId,
    ...(ctx.auth === 'bearer' ? { Authorization: `Bearer \${${ctx.apiKeyEnv}}` } : {}),
  };
}

const json = (value: unknown) => JSON.stringify(value, null, 2);

/** Copyable UI steps for apps configured in a form rather than a file. */
function uiSteps(ctx: ConnectorContext, steps: string[], headers = true): string {
  const lines = [...steps.map((step, i) => `${i + 1}. ${step}`), '', `URL: ${ctx.mcpUrl}`];
  if (headers) {
    lines.push(`Header: ${ctx.clientIdHeader}: ${ctx.clientId}`);
    if (ctx.auth === 'bearer') {
      lines.push(`Header: Authorization: Bearer <value of ${ctx.apiKeyEnv}>`);
    }
  }
  return `${lines.join('\n')}\n`;
}

/** The `mcp` tool object hosted model APIs take; the vendor calls this URL. */
function apiTool(
  ctx: ConnectorContext,
  withHeaders: boolean,
  extra: Record<string, unknown> = {},
) {
  return {
    type: 'mcp',
    server_label: 'voicestudio',
    server_url: ctx.mcpUrl,
    ...(withHeaders ? { headers: headerMap(ctx) } : {}),
    ...(!withHeaders && ctx.auth === 'bearer'
      ? { authorization: `<value of ${ctx.apiKeyEnv}>` }
      : {}),
    ...extra,
  };
}

const CLAUDE_DESKTOP_FILE =
  'macOS ~/Library/Application Support/Claude/claude_desktop_config.json, Windows %APPDATA%\\Claude\\claude_desktop_config.json';

export const ASSISTANT_CONNECTORS: ConnectorEntry[] = [
  // ---- Hosted chat apps: connectors are added in settings and called from the vendor's cloud ----
  {
    name: 'Claude',
    url: 'https://claude.ai/download',
    category: 'assistants',
    logo: claudeLogo,
    docs: 'https://modelcontextprotocol.io/docs/develop/connect-local-servers',
    capabilities: ['mcp'],
    // claude_desktop_config.json only launches local (stdio) servers; remote custom
    // connectors are a separate, cloud-side setting (see the Claude.ai entry).
    shape: { kind: 'mcpRemote', file: CLAUDE_DESKTOP_FILE },
  },
  {
    name: 'Claude.ai',
    url: 'https://claude.ai',
    category: 'assistants',
    logo: claudeLogo,
    docs: 'https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp',
    capabilities: ['mcp'],
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'ChatGPT',
    url: 'https://chatgpt.com',
    category: 'assistants',
    logo: openaiLogo,
    docs: 'https://developers.openai.com/api/docs/guides/developer-mode',
    capabilities: ['mcp'],
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Le Chat',
    url: 'https://chat.mistral.ai',
    category: 'assistants',
    logo: leChatLogo,
    docs: 'https://docs.mistral.ai/le-chat/knowledge-integrations/connectors/mcp-connectors',
    capabilities: ['mcp'],
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Gemini',
    url: 'https://gemini.google.com',
    category: 'assistants',
    logo: geminiLogo,
    docs: 'https://developers.google.com/connected-apps/mcp/dev-mode/usage',
    capabilities: ['mcp'],
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Perplexity',
    url: 'https://www.perplexity.ai',
    category: 'assistants',
    logo: perplexityLogo,
    docs: 'https://www.perplexity.ai/help-center/en/articles/13915507-adding-custom-remote-connectors',
    capabilities: ['mcp'],
    // Custom connector form: Transport = Streamable HTTP, no custom-header field,
    // network access Public (or Cloudflare Access).
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Manus',
    url: 'https://manus.im',
    category: 'assistants',
    logo: manusLogo,
    docs: 'https://manus.im/docs/integrations/custom-mcp',
    capabilities: ['mcp'],
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'MindPal',
    url: 'https://mindpal.space',
    category: 'assistants',
    logo: mindpalLogo,
    docs: 'https://docs.mindpal.space/agent/mcp',
    capabilities: ['mcp'],
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Amazon Quick Suite',
    url: 'https://aws.amazon.com/quicksuite/',
    category: 'assistants',
    logo: amazonQuickSuiteLogo,
    docs: 'https://docs.aws.amazon.com/quicksuite/latest/userguide/mcp-integration.html',
    capabilities: ['mcp'],
    shape: { kind: 'mcpUi' },
  },

  // ---- Desktop and self-hosted chat apps with an MCP client ----
  {
    name: 'Raycast',
    url: 'https://www.raycast.com',
    category: 'assistants',
    logo: raycastLogo,
    docs: 'https://manual.raycast.com/ai/model-context-protocol',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'text',
      file: 'Raycast: Install MCP Server',
      render: (ctx) =>
        uiSteps(ctx, [
          'Run the "Install MCP Server" command (or Manage MCP Servers > Install New Server).',
          'Choose the HTTP transport (Streamable HTTP is supported).',
          'Paste the URL below and add the headers.',
        ]),
    },
  },
  {
    name: 'LM Studio',
    url: 'https://lmstudio.ai',
    category: 'llm',
    logo: lmStudioLogo,
    docs: 'https://lmstudio.ai/docs/app/mcp',
    capabilities: ['mcp', 'localLlm'],
    shape: {
      kind: 'mcpJson',
      file: '~/.lmstudio/mcp.json (Windows %USERPROFILE%\\.lmstudio\\mcp.json; or Program > Install > Edit mcp.json)',
      root: 'mcpServers',
    },
  },
  {
    name: 'Open WebUI',
    url: 'https://openwebui.com',
    category: 'assistants',
    logo: openWebuiLogo,
    docs: 'https://docs.openwebui.com/features/extensibility/mcp',
    capabilities: ['mcp', 'selfHost'],
    shape: {
      kind: 'custom',
      language: 'text',
      file: 'Admin Settings > Integrations > External Tool Servers',
      render: (ctx) =>
        [
          '1. Click "+ Add Connection" and set Type to "MCP (Streamable HTTP)" (Open WebUI 0.6.31+).',
          '2. Paste the URL below. Open WebUI\'s server makes the call, so inside Docker use host.docker.internal instead of 127.0.0.1.',
          '3. Paste the JSON below into the Headers field.',
          '',
          `URL: ${ctx.mcpUrl}`,
          'Headers:',
          json(headerMap(ctx)),
          '',
        ].join('\n'),
    },
  },
  {
    name: 'LibreChat',
    url: 'https://www.librechat.ai',
    category: 'assistants',
    logo: librechatLogo,
    docs: 'https://www.librechat.ai/docs/configuration/librechat_yaml/object_structure/mcp_servers',
    capabilities: ['mcp', 'selfHost'],
    shape: {
      kind: 'custom',
      language: 'yaml',
      file: 'librechat.yaml (restart LibreChat afterwards)',
      render: (ctx) =>
        [
          'mcpServers:',
          '  voicestudio:',
          '    type: streamable-http',
          `    url: ${JSON.stringify(ctx.mcpUrl)}`,
          '    headers:',
          `      ${ctx.clientIdHeader}: ${JSON.stringify(ctx.clientId)}`,
          ...(ctx.auth === 'bearer'
            ? [`      Authorization: "Bearer \${${ctx.apiKeyEnv}}"`]
            : []),
          '',
        ].join('\n'),
    },
  },
  {
    name: 'AnythingLLM',
    url: 'https://anythingllm.com',
    category: 'assistants',
    logo: anythingllmLogo,
    docs: 'https://docs.anythingllm.com/mcp-compatibility/overview',
    capabilities: ['mcp', 'selfHost', 'localLlm'],
    shape: {
      kind: 'mcpJson',
      file: '<storage>/plugins/anythingllm_mcp_servers.json (Desktop: Windows %APPDATA%\\anythingllm-desktop\\storage, macOS ~/Library/Application Support/anythingllm-desktop/storage, Linux ~/.config/anythingllm-desktop/storage)',
      root: 'mcpServers',
      type: 'streamable',
    },
  },
  {
    name: 'Cherry Studio',
    url: 'https://www.cherry-ai.com',
    category: 'assistants',
    logo: cherryStudioLogo,
    docs: 'https://docs.cherry-ai.com/advanced-basic/mcp/config',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'Settings > MCP Servers > Add > Import from JSON',
      render: (ctx) =>
        json({
          mcpServers: {
            voicestudio: { type: 'streamableHttp', baseUrl: ctx.mcpUrl, headers: headerMap(ctx) },
          },
        }),
    },
  },
  {
    name: 'Msty',
    url: 'https://msty.ai',
    category: 'assistants',
    logo: mstyLogo,
    docs: 'https://docs.msty.ai/studio/v3/toolbox/tools',
    capabilities: ['mcp', 'localLlm'],
    shape: {
      kind: 'custom',
      language: 'text',
      file: 'Msty Studio: Toolbox > Tools',
      render: (ctx) =>
        uiSteps(
          ctx,
          [
            'Add New Tool and choose "HTTP" (MCP server URL; Msty uses Streamable HTTP).',
            'Paste the URL below.',
            'Authentication: leave none for a loopback backend, or use the Bearer token option with your API key for a remote one.',
            'Test the tool, then Save.',
          ],
          false,
        ),
    },
  },
  {
    name: 'Jan',
    url: 'https://jan.ai',
    category: 'assistants',
    logo: janLogo,
    docs: 'https://docs.jan.ai/agent/mcp',
    capabilities: ['mcp', 'localLlm'],
    shape: {
      kind: 'mcpJson',
      file: 'mcp_config.json in the Jan data folder (Windows %APPDATA%\\Jan\\data, macOS ~/Library/Application Support/Jan/data, Linux ~/.local/share/Jan/data)',
      root: 'mcpServers',
      type: 'http',
    },
  },
  {
    name: 'Chatbox',
    url: 'https://chatboxai.app',
    category: 'assistants',
    logo: chatboxLogo,
    docs: 'https://docs.chatboxai.app/en/guides/mcp',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'Settings > MCP > Add Server (paste JSON)',
      render: (ctx) =>
        json({ mcpServers: { voicestudio: { url: ctx.mcpUrl, headers: headerMap(ctx) } } }),
    },
  },
  {
    name: 'BoltAI',
    url: 'https://boltai.com',
    category: 'assistants',
    logo: boltaiLogo,
    docs: 'https://help.boltai.com/en/articles/3595143-mcp-servers-and-connectors',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'text',
      file: 'BoltAI: Settings > Connectors',
      render: (ctx) =>
        uiSteps(ctx, [
          'Click + and enter a name and the endpoint URL below.',
          'Under Authentication choose "Custom headers", then Authenticate > Add Header for each header.',
        ]),
    },
  },
  {
    name: 'ChatWise',
    url: 'https://chatwise.app',
    category: 'assistants',
    logo: chatwiseLogo,
    docs: 'https://docs.chatwise.app/tools',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'text',
      file: 'ChatWise: Settings > Tools',
      render: (ctx) =>
        uiSteps(
          ctx,
          [
            'Add a tool of type "Streamable HTTP MCP" (the SSE type is deprecated).',
            'Paste the URL below.',
          ],
          false,
        ),
    },
  },
  {
    name: 'Typing Mind',
    url: 'https://www.typingmind.com',
    category: 'assistants',
    logo: typingMindLogo,
    docs: 'https://docs.typingmind.com/model-context-protocol-in-typingmind',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'text',
      file: 'Typing Mind: Plugins > MCPs',
      render: (ctx) =>
        uiSteps(ctx, [
          'Add MCP > Add Custom MCP Server; enter a connection name.',
          'Paste the server URL below. A local URL needs the Private MCP Connector (TypingMind Cloud cannot reach 127.0.0.1).',
          'Under Advanced options add the custom HTTP headers.',
        ]),
    },
  },
  {
    name: 'Dive',
    url: 'https://github.com/OpenAgentPlatform/Dive',
    category: 'assistants',
    logo: diveLogo,
    docs: 'https://github.com/OpenAgentPlatform/Dive/blob/main/MCP_SETUP.md',
    capabilities: ['mcp', 'localLlm'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: '~/.dive/config/mcp_config.json (Windows %USERPROFILE%\\.dive\\config\\mcp_config.json)',
      render: (ctx) =>
        json({
          mcpServers: {
            voicestudio: {
              transport: 'streamable',
              url: ctx.mcpUrl,
              headers: headerMap(ctx),
              enabled: true,
            },
          },
        }),
    },
  },
  {
    name: 'HuggingFace Chat UI',
    url: 'https://github.com/huggingface/chat-ui',
    category: 'assistants',
    logo: huggingfaceLogo,
    docs: 'https://github.com/huggingface/chat-ui',
    capabilities: ['mcp', 'selfHost'],
    shape: {
      kind: 'custom',
      language: 'shell',
      file: '.env.local of your chat-ui checkout',
      render: (ctx) =>
        `MCP_SERVERS=${JSON.stringify([
          { name: 'voicestudio', url: ctx.mcpUrl, headers: headerMap(ctx) },
        ])}\n`,
    },
  },

  // ---- Local LLM runners, terminal chat clients and hosts ----
  {
    name: 'ollmcp',
    url: 'https://github.com/jonigl/mcp-client-for-ollama',
    category: 'llm',
    logo: ollamaLogo,
    docs: 'https://github.com/jonigl/mcp-client-for-ollama',
    capabilities: ['mcp', 'localLlm'],
    shape: {
      kind: 'mcpJson',
      file: '~/.config/ollmcp/mcp.json (or .mcp.json in a project; ollmcp -j <file>)',
      root: 'mcpServers',
      type: 'streamable_http',
    },
  },
  {
    name: 'oterm',
    url: 'https://github.com/ggozad/oterm',
    category: 'llm',
    logo: ollamaLogo,
    docs: 'https://ggozad.github.io/oterm/mcp/',
    capabilities: ['mcp', 'localLlm'],
    shape: { kind: 'mcpJson', file: 'oterm config.json (see the oterm MCP docs for its location)', root: 'mcpServers' },
  },
  {
    name: 'mcp-cli',
    url: 'https://github.com/chrishayuk/mcp-cli',
    category: 'assistants',
    logo: mcpCliLogo,
    docs: 'https://github.com/chrishayuk/mcp-cli',
    capabilities: ['mcp'],
    shape: {
      kind: 'mcpJson',
      file: 'server_config.json (mcp-cli --config-file <file>)',
      root: 'mcpServers',
    },
  },
  {
    name: 'fast-agent',
    url: 'https://fast-agent.ai',
    category: 'llm',
    logo: fastAgentLogo,
    docs: 'https://fast-agent.ai/mcp/client-servers/',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'yaml',
      file: 'fast-agent.yaml',
      render: (ctx) =>
        [
          'mcp:',
          '  servers:',
          '    voicestudio:',
          '      transport: http',
          `      url: ${JSON.stringify(ctx.mcpUrl)}`,
          '      headers:',
          `        ${ctx.clientIdHeader}: ${JSON.stringify(ctx.clientId)}`,
          ...(ctx.auth === 'bearer'
            ? [`        Authorization: "Bearer \${${ctx.apiKeyEnv}}"`]
            : []),
          '',
        ].join('\n'),
    },
  },
  {
    name: 'Hugging Face MCPClient',
    url: 'https://huggingface.co/docs/huggingface_hub/package_reference/mcp',
    category: 'llm',
    logo: huggingfaceLogo,
    docs: 'https://huggingface.co/docs/huggingface_hub/package_reference/mcp',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        [
          'import os',
          'from huggingface_hub import MCPClient',
          '',
          'client = MCPClient()',
          'await client.add_mcp_server(',
          '    type="http",  # Streamable HTTP',
          `    url="${ctx.mcpUrl}",`,
          `    headers={"${ctx.clientIdHeader}": "${ctx.clientId}"${
            ctx.auth === 'bearer'
              ? `, "Authorization": "Bearer " + os.environ["${ctx.apiKeyEnv}"]`
              : ''
          }},`,
          ')',
          '',
        ].join('\n'),
    },
  },
  {
    name: 'BeeAI',
    url: 'https://framework.beeai.dev',
    category: 'frameworks',
    logo: beeaiLogo,
    docs: 'https://framework.beeai.dev/modules/tools',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        [
          ...(ctx.auth === 'bearer' ? ['import os'] : []),
          'from beeai_framework.tools.mcp import MCPTool',
          'from mcp.client.streamable_http import streamablehttp_client',
          '',
          'headers = {',
          `    "${ctx.clientIdHeader}": "${ctx.clientId}",`,
          ...(ctx.auth === 'bearer'
            ? [`    "Authorization": "Bearer " + os.environ["${ctx.apiKeyEnv}"],`]
            : []),
          '}',
          `client = streamablehttp_client("${ctx.mcpUrl}", headers=headers)`,
          'tools = await MCPTool.from_client(client)',
          '',
        ].join('\n'),
    },
  },
  {
    name: 'LiteLLM',
    url: 'https://www.litellm.ai',
    category: 'llm',
    logo: litellmLogo,
    docs: 'https://docs.litellm.ai/docs/mcp',
    capabilities: ['mcp', 'selfHost'],
    shape: {
      kind: 'custom',
      language: 'yaml',
      file: 'config.yaml of the LiteLLM proxy',
      render: (ctx) =>
        [
          'mcp_servers:',
          '  voicestudio:',
          `    url: ${JSON.stringify(ctx.mcpUrl)}`,
          '    transport: "http"',
          '    static_headers:',
          `      ${ctx.clientIdHeader}: ${JSON.stringify(ctx.clientId)}`,
          ...(ctx.auth === 'bearer'
            ? [
                '    auth_type: "bearer_token"',
                `    auth_value: os.environ/${ctx.apiKeyEnv}`,
              ]
            : []),
          '',
        ].join('\n'),
    },
  },

  // ---- Hosted model APIs: the vendor's servers call the MCP URL (public https needed) ----
  {
    name: 'Claude API',
    url: 'https://platform.claude.com',
    category: 'llm',
    logo: claudeLogo,
    docs: 'https://platform.claude.com/docs/en/agents-and-tools/mcp-connector',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'a Messages request with the anthropic-beta: mcp-client-2025-11-20 header',
      render: (ctx) =>
        json({
          mcp_servers: [
            {
              type: 'url',
              url: ctx.mcpUrl,
              name: 'voicestudio',
              ...(ctx.auth === 'bearer'
                ? { authorization_token: `<value of ${ctx.apiKeyEnv}>` }
                : {}),
            },
          ],
          tools: [{ type: 'mcp_toolset', mcp_server_name: 'voicestudio' }],
        }),
    },
  },
  {
    name: 'OpenAI API',
    url: 'https://platform.openai.com',
    category: 'llm',
    logo: openaiLogo,
    docs: 'https://developers.openai.com/api/docs/guides/tools-connectors-mcp',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'the tools array of a Responses API request',
      render: (ctx) => json({ tools: [apiTool(ctx, false, { require_approval: 'never' })] }),
    },
  },
  {
    name: 'Groq',
    url: 'https://groq.com',
    category: 'llm',
    logo: groqLogo,
    docs: 'https://console.groq.com/docs/tool-use/remote-mcp',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'the tools array of a Responses API request',
      render: (ctx) => json({ tools: [apiTool(ctx, true, { require_approval: 'never' })] }),
    },
  },
  {
    name: 'Grok',
    url: 'https://x.ai',
    category: 'llm',
    logo: grokLogo,
    docs: 'https://docs.x.ai/developers/tools/remote-mcp',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'the tools array of an xAI Responses API request',
      render: (ctx) => json({ tools: [apiTool(ctx, true)] }),
    },
  },
  {
    name: 'Perplexity API',
    url: 'https://docs.perplexity.ai',
    category: 'llm',
    logo: perplexityLogo,
    docs: 'https://docs.perplexity.ai/docs/agent-api/tools/mcp',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'the tools array of an Agent API request',
      render: (ctx) => json({ tools: [apiTool(ctx, true)] }),
    },
  },
  {
    name: 'Gemini API',
    url: 'https://ai.google.dev',
    category: 'llm',
    logo: geminiLogo,
    docs: 'https://aistudio.google.com/api-reference/interactions-api.md',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'the tools array of an Interactions API request',
      render: (ctx) =>
        json({
          tools: [
            { type: 'mcp_server', name: 'voicestudio', url: ctx.mcpUrl, headers: headerMap(ctx) },
          ],
        }),
    },
  },
  {
    name: 'Mistral AI',
    url: 'https://mistral.ai',
    category: 'llm',
    logo: leChatLogo,
    docs: 'https://docs.mistral.ai/studio/connectors/management',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'the body of POST https://api.mistral.ai/v1/connectors',
      render: (ctx) =>
        json({
          name: 'voicestudio',
          server: ctx.mcpUrl,
          protocol: 'mcp',
          visibility: 'private',
          headers: headerMap(ctx),
        }),
    },
  },
  {
    name: 'Fireworks AI',
    url: 'https://fireworks.ai',
    category: 'llm',
    logo: fireworksLogo,
    docs: 'https://docs.fireworks.ai/guides/response-api',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'the tools array of a Responses API request',
      render: (ctx) => json({ tools: [{ type: 'mcp', server_url: ctx.mcpUrl }] }),
    },
  },
  {
    name: 'mcphost',
    url: 'https://github.com/mark3labs/mcphost',
    category: 'llm',
    logo: mcphostLogo,
    docs: 'https://github.com/mark3labs/mcphost#remote-servers',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'json',
      file: '~/.mcphost.json',
      render: (ctx) =>
        json({
          mcpServers: {
            voicestudio: {
              type: 'remote',
              url: ctx.mcpUrl,
              headers: [
                `${ctx.clientIdHeader}: ${ctx.clientId}`,
                ...(ctx.auth === 'bearer'
                  ? [`Authorization: Bearer \${env://${ctx.apiKeyEnv}}`]
                  : []),
              ],
            },
          },
        }),
    },
  },
  {
    name: 'Onyx',
    url: 'https://www.onyx.app',
    category: 'assistants',
    logo: onyxLogo,
    docs: 'https://docs.onyx.app/admins/actions/mcp',
    capabilities: ['mcp'],
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        uiSteps(ctx, [
          'Open Admin Panel > Plugins, click Add and select MCP',
          'Choose a custom server, paste the URL below and pick API key authentication',
          'Under Advanced settings add the custom headers below',
        ]),
    },
  },
];
