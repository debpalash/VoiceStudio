import type { ConnectorContext, ConnectorEntry } from './types';
import logoClaudeAgentSdk from '@shared/assets/integrations/claude-agent-sdk.svg';
import logoOpenaiAgentsJs from '@shared/assets/integrations/openai-agents-js.svg';
import logoMcpPythonSdk from '@shared/assets/integrations/mcp-python-sdk.svg';
import logoAgentZero from '@shared/assets/integrations/agent-zero.png';
import logoNanobot from '@shared/assets/integrations/nanobot.png';
import logoApacheCamel from '@shared/assets/integrations/apache-camel.png';
import logoApacheNifi from '@shared/assets/integrations/apache-nifi.svg';
import logoCamunda from '@shared/assets/integrations/camunda.svg';
import logoConductorOss from '@shared/assets/integrations/conductor-oss.png';
import logoRedpandaConnect from '@shared/assets/integrations/redpanda-connect.png';
import logoArgoWorkflows from '@shared/assets/integrations/argo-workflows.svg';
import logoAnsible from '@shared/assets/integrations/ansible.svg';
import logoJenkins from '@shared/assets/integrations/jenkins.svg';
import logoGoogleCloudWorkflows from '@shared/assets/integrations/google-cloud-workflows.svg';
import logoTypebot from '@shared/assets/integrations/typebot.svg';
import logoActivepieces from '@shared/assets/integrations/activepieces.svg';
import logoAgno from '@shared/assets/integrations/agno.png';
import logoApacheAirflow from '@shared/assets/integrations/apache-airflow.svg';
import logoAppsmith from '@shared/assets/integrations/appsmith.svg';
import logoAutogen from '@shared/assets/integrations/autogen.png';
import logoAzureAiFoundry from '@shared/assets/integrations/azure-ai-foundry.png';
import logoAzureLogicApps from '@shared/assets/integrations/azure-logic-apps.png';
import logoBotpress from '@shared/assets/integrations/botpress.png';
import logoBudibase from '@shared/assets/integrations/budibase.svg';
import logoCamelAi from '@shared/assets/integrations/camel-ai.png';
import logoCloudflareAgents from '@shared/assets/integrations/cloudflare-agents.svg';
import logoCrewai from '@shared/assets/integrations/crewai.svg';
import logoDeepgramVoiceAgent from '@shared/assets/integrations/deepgram-voice-agent.svg';
import logoDify from '@shared/assets/integrations/dify.svg';
import logoElevenlabsAgents from '@shared/assets/integrations/elevenlabs-agents.svg';
import logoFastmcp from '@shared/assets/integrations/fastmcp.svg';
import logoFlowise from '@shared/assets/integrations/flowise.png';
import logoGenkit from '@shared/assets/integrations/genkit.png';
import logoGoogleAdk from '@shared/assets/integrations/google-adk.png';
import logoGoogleAppsScript from '@shared/assets/integrations/google-apps-script.png';
import logoGriptape from '@shared/assets/integrations/griptape.png';
import logoGumloop from '@shared/assets/integrations/gumloop.ico';
import logoHaystack from '@shared/assets/integrations/haystack.png';
import logoHomeAssistant from '@shared/assets/integrations/home-assistant.svg';
import logoIbmContextforge from '@shared/assets/integrations/ibm-contextforge.png';
import logoKestra from '@shared/assets/integrations/kestra.svg';
import logoLangchain from '@shared/assets/integrations/langchain.svg';
import logoLangchain4j from '@shared/assets/integrations/langchain4j.png';
import logoLangflow from '@shared/assets/integrations/langflow.svg';
import logoLanggraph from '@shared/assets/integrations/langgraph.svg';
import logoLetta from '@shared/assets/integrations/letta.png';
import logoLindy from '@shared/assets/integrations/lindy.png';
import logoLinear from '@shared/assets/integrations/linear.svg';
import logoLivekitAgents from '@shared/assets/integrations/livekit-agents.svg';
import logoLlamaindex from '@shared/assets/integrations/llamaindex.svg';
import logoMake from '@shared/assets/integrations/make.svg';
import logoMastra from '@shared/assets/integrations/mastra.svg';
import logoMcpUse from '@shared/assets/integrations/mcp-use.svg';
import logoMcpjungle from '@shared/assets/integrations/mcpjungle.png';
import logoMetamcp from '@shared/assets/integrations/metamcp.ico';
import logoMicrosoftAgentFramework from '@shared/assets/integrations/microsoft-agent-framework.png';
import logoMicrosoftCopilotStudio from '@shared/assets/integrations/microsoft-copilot-studio.png';
import logoNodeRed from '@shared/assets/integrations/node-red.svg';
import logoNotion from '@shared/assets/integrations/notion.svg';
import logoPipecat from '@shared/assets/integrations/pipecat.svg';
import logoPipedream from '@shared/assets/integrations/pipedream.png';
import logoPortkey from '@shared/assets/integrations/portkey.png';
import logoPydanticAi from '@shared/assets/integrations/pydantic-ai.svg';
import logoQuarkusLangchain4j from '@shared/assets/integrations/quarkus-langchain4j.png';
import logoRelevanceAi from '@shared/assets/integrations/relevance-ai.png';
import logoRetellAi from '@shared/assets/integrations/retell-ai.png';
import logoRetool from '@shared/assets/integrations/retool.svg';
import logoRivet from '@shared/assets/integrations/rivet.png';
import logoSemanticKernel from '@shared/assets/integrations/semantic-kernel.png';
import logoSim from '@shared/assets/integrations/sim.png';
import logoSlack from '@shared/assets/integrations/slack.svg';
import logoSmolagents from '@shared/assets/integrations/smolagents.svg';
import logoStackAi from '@shared/assets/integrations/stack-ai.svg';
import logoStrandsAgents from '@shared/assets/integrations/strands-agents.svg';
import logoTines from '@shared/assets/integrations/tines.png';
import logoTooljet from '@shared/assets/integrations/tooljet.ico';
import logoTrayAi from '@shared/assets/integrations/tray-ai.svg';
import logoVapi from '@shared/assets/integrations/vapi.svg';
import logoVercelAiSdk from '@shared/assets/integrations/vercel-ai-sdk.svg';
import logoVoiceflow from '@shared/assets/integrations/voiceflow.png';
import logoVoltagent from '@shared/assets/integrations/voltagent.ico';
import logoWindmill from '@shared/assets/integrations/windmill.png';
import logoWorkato from '@shared/assets/integrations/workato.png';
import logoZapier from '@shared/assets/integrations/zapier.svg';

/**
 * Agent frameworks, agent builders, workflow automation and MCP gateways.
 * Every `docs` link is the vendor's own page for the mechanism used; where a
 * platform calls from its own cloud, the snippet says it needs a public HTTPS
 * address (see ./README.md). Credentials are never inlined.
 */

const q = (value: string) => JSON.stringify(value);

/** Python: optional `import os` line, then `HEADERS = {...}`. */
function pyHeaders(ctx: ConnectorContext): string {
  return [
    'HEADERS = {',
    `    ${q(ctx.clientIdHeader)}: ${q(ctx.clientId)},`,
    ...(ctx.auth === 'bearer'
      ? [`    "Authorization": "Bearer " + os.environ[${q(ctx.apiKeyEnv)}],`]
      : []),
    '}',
  ].join('\n');
}

function py(
  ctx: ConnectorContext,
  install: string,
  imports: string[],
  body: string[],
): string {
  // Snippets carry no comment-only lines; the install hint trails the first import.
  const [first, ...rest] = imports;
  return [
    ...(ctx.auth === 'bearer' ? ['import os'] : []),
    `${first}  # ${install}`,
    ...rest,
    '',
    pyHeaders(ctx),
    '',
    ...body,
    '',
  ].join('\n');
}

/** TypeScript/JavaScript: `const HEADERS = {...}`. */
function tsHeaders(ctx: ConnectorContext): string {
  return [
    'const HEADERS: Record<string, string> = {',
    `  ${q(ctx.clientIdHeader)}: ${q(ctx.clientId)},`,
    ...(ctx.auth === 'bearer'
      ? [`  Authorization: 'Bearer ' + process.env.${ctx.apiKeyEnv},`]
      : []),
    '};',
  ].join('\n');
}

function ts(ctx: ConnectorContext, install: string, imports: string[], body: string[]): string {
  const [first, ...rest] = imports;
  return [`${first} // ${install}`, ...rest, '', tsHeaders(ctx), '', ...body, ''].join('\n');
}

/** Header map for JSON/YAML configs; the key is a placeholder to substitute. */
function headerMap(ctx: ConnectorContext): Record<string, string> {
  return {
    [ctx.clientIdHeader]: ctx.clientId,
    ...(ctx.auth === 'bearer' ? { Authorization: `Bearer <${ctx.apiKeyEnv}>` } : {}),
  };
}

const json = (value: unknown) => JSON.stringify(value, null, 2) + '\n';

/** Numbered UI steps followed by the values to enter. */
function ui(
  ctx: ConnectorContext,
  steps: string[],
  opts: { headers?: boolean; hosted?: boolean; token?: boolean } = {},
): string {
  const lines = steps.map((step, index) => `${index + 1}. ${step}`);
  lines.push('', `Server URL: ${ctx.mcpUrl}`);
  if (opts.headers) lines.push(`Header: ${ctx.clientIdHeader}: ${ctx.clientId}`);
  if (ctx.auth === 'bearer') {
    lines.push(
      opts.headers
        ? `Header: Authorization: Bearer <${ctx.apiKeyEnv}>`
        : opts.token
          ? `Bearer token / API key: <${ctx.apiKeyEnv}>`
          : '(This server requires your API key as a Bearer token.)',
    );
  }
  if (opts.hosted) {
    lines.push(
      '',
      'This service calls the server from its own cloud: use a public HTTPS address for VoiceStudio (for example a tunnel) instead of a loopback one.',
    );
  }
  return lines.join('\n') + '\n';
}

const mcp = ['mcp'] as const;
const speech = ['speechApi', 'transcriptionApi', 'workflow'] as const;

export const PLATFORM_CONNECTORS: ConnectorEntry[] = [
  // ---- Agent frameworks and SDKs: Python ---------------------------------
  {
    name: 'LangChain',
    url: 'https://www.langchain.com',
    category: 'frameworks',
    logo: logoLangchain,
    docs: 'https://docs.langchain.com/oss/python/langchain/mcp',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install langchain-mcp-adapters', [
          'from langchain_mcp_adapters.client import MultiServerMCPClient',
        ], [
          'client = MultiServerMCPClient({',
          '    "voicestudio": {',
          '        "transport": "http",  # Streamable HTTP',
          `        "url": ${q(ctx.mcpUrl)},`,
          '        "headers": HEADERS,',
          '    }',
          '})',
          'tools = await client.get_tools()  # hand these to your LangChain agent',
        ]),
    },
  },
  {
    name: 'LangGraph',
    url: 'https://www.langchain.com/langgraph',
    category: 'frameworks',
    logo: logoLanggraph,
    docs: 'https://docs.langchain.com/oss/python/langchain/mcp',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install langgraph langchain-mcp-adapters', [
          'from langchain_mcp_adapters.client import MultiServerMCPClient',
        ], [
          'client = MultiServerMCPClient({',
          '    "voicestudio": {',
          '        "transport": "http",  # Streamable HTTP',
          `        "url": ${q(ctx.mcpUrl)},`,
          '        "headers": HEADERS,',
          '    }',
          '})',
          'tools = await client.get_tools()  # bind to a LangGraph agent or ToolNode',
        ]),
    },
  },
  {
    name: 'CrewAI',
    url: 'https://www.crewai.com',
    category: 'frameworks',
    logo: logoCrewai,
    docs: 'https://docs.crewai.com/en/mcp/overview',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install crewai', [
          'from crewai import Agent',
          'from crewai.mcp import MCPServerHTTP',
        ], [
          'agent = Agent(',
          '    role="Voice producer",',
          '    goal="Generate and transcribe speech with VoiceStudio",',
          '    backstory="Uses the VoiceStudio MCP tools.",',
          '    mcps=[MCPServerHTTP(',
          `        url=${q(ctx.mcpUrl)},`,
          '        headers=HEADERS,',
          '        streamable=True,',
          '    )],',
          ')',
        ]),
    },
  },
  {
    name: 'Pydantic AI',
    url: 'https://ai.pydantic.dev',
    category: 'frameworks',
    logo: logoPydanticAi,
    docs: 'https://pydantic.dev/docs/ai/mcp/client/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install "pydantic-ai-slim[mcp]"', [
          'from pydantic_ai import Agent',
          'from pydantic_ai.mcp import MCPToolset',
        ], [
          `toolset = MCPToolset(${q(ctx.mcpUrl)}, headers=HEADERS)`,
          'agent = Agent("<provider>:<model>", toolsets=[toolset])  # your model',
        ]),
    },
  },
  {
    name: 'Google ADK',
    url: 'https://adk.dev',
    category: 'frameworks',
    logo: logoGoogleAdk,
    docs: 'https://adk.dev/tools-custom/mcp-tools/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install google-adk', [
          'from google.adk.agents import LlmAgent',
          'from google.adk.tools.mcp_tool import McpToolset',
          'from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams',
        ], [
          'root_agent = LlmAgent(',
          '    model="gemini-flash-latest",  # your model',
          '    name="voice_agent",',
          '    instruction="Use the VoiceStudio tools for speech tasks.",',
          '    tools=[McpToolset(connection_params=StreamableHTTPConnectionParams(',
          `        url=${q(ctx.mcpUrl)},`,
          '        headers=HEADERS,',
          '    ))],',
          ')',
        ]),
    },
  },
  {
    name: 'LlamaIndex',
    url: 'https://www.llamaindex.ai',
    category: 'frameworks',
    logo: logoLlamaindex,
    docs: 'https://developers.llamaindex.ai/python/framework-api-reference/tools/mcp/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install llama-index-tools-mcp', [
          'from llama_index.tools.mcp import BasicMCPClient, McpToolSpec',
        ], [
          `client = BasicMCPClient(${q(ctx.mcpUrl)}, headers=HEADERS)`,
          'tools = await McpToolSpec(client=client).to_tool_list_async()',
        ]),
    },
  },
  {
    name: 'Semantic Kernel',
    url: 'https://learn.microsoft.com/semantic-kernel',
    category: 'frameworks',
    logo: logoSemanticKernel,
    docs: 'https://learn.microsoft.com/en-us/semantic-kernel/concepts/plugins/adding-mcp-plugins',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install "semantic-kernel[mcp]"', [
          'from semantic_kernel import Kernel',
          'from semantic_kernel.connectors.mcp import MCPStreamableHttpPlugin',
        ], [
          'kernel = Kernel()',
          'async with MCPStreamableHttpPlugin(',
          '    name="VoiceStudio",',
          `    url=${q(ctx.mcpUrl)},`,
          '    headers=HEADERS,',
          ') as plugin:',
          '    kernel.add_plugin(plugin)',
        ]),
    },
  },
  {
    name: 'AutoGen',
    url: 'https://microsoft.github.io/autogen/',
    category: 'frameworks',
    logo: logoAutogen,
    docs: 'https://microsoft.github.io/autogen/stable/reference/python/autogen_ext.tools.mcp.html',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install -U "autogen-ext[mcp]"', [
          'from autogen_ext.tools.mcp import StreamableHttpServerParams, mcp_server_tools',
        ], [
          'params = StreamableHttpServerParams(',
          `    url=${q(ctx.mcpUrl)},`,
          '    headers=HEADERS,',
          '    timeout=30.0,',
          ')',
          'tools = await mcp_server_tools(params)  # pass to AssistantAgent(tools=tools)',
        ]),
    },
  },
  {
    name: 'Agno',
    url: 'https://www.agno.com',
    category: 'frameworks',
    logo: logoAgno,
    docs: 'https://docs.agno.com/tools/mcp/transports/streamable_http',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install "agno[mcp]"', [
          'from agno.tools.mcp import MCPTools, StreamableHTTPClientParams',
        ], [
          'params = StreamableHTTPClientParams(',
          `    url=${q(ctx.mcpUrl)},`,
          '    headers=HEADERS,',
          ')',
          'async with MCPTools(server_params=params, transport="streamable-http") as voicestudio:',
          '    ...  # Agent(tools=[voicestudio])',
        ]),
    },
  },
  {
    name: 'Haystack',
    url: 'https://haystack.deepset.ai',
    category: 'frameworks',
    logo: logoHaystack,
    docs: 'https://docs.haystack.deepset.ai/reference/integrations-mcp',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install mcp-haystack', [
          'from haystack_integrations.tools.mcp import MCPToolset, StreamableHttpServerInfo',
        ], [
          'toolset = MCPToolset(server_info=StreamableHttpServerInfo(',
          `    url=${q(ctx.mcpUrl)},`,
          '    headers=HEADERS,',
          '))',
        ]),
    },
  },
  {
    name: 'Strands Agents',
    url: 'https://strandsagents.com',
    category: 'frameworks',
    logo: logoStrandsAgents,
    docs: 'https://strandsagents.com/docs/user-guide/sdk/tools/mcp-transports/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install strands-agents', [
          'from strands import Agent',
          'from strands.tools.mcp import MCPClient',
        ], [
          `voicestudio = MCPClient(url=${q(ctx.mcpUrl)}, headers=HEADERS)`,
          'with voicestudio:',
          '    agent = Agent(tools=voicestudio.list_tools_sync())',
        ]),
    },
  },
  {
    name: 'Letta',
    url: 'https://www.letta.com',
    category: 'frameworks',
    logo: logoLetta,
    docs: 'https://docs.letta.com/guides/mcp/remote',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install letta-client', [
          'from letta_client import Letta',
        ], [
          'client = Letta()  # your Letta server; it must be able to reach the URL below',
          'server = client.mcp_servers.create(',
          '    server_name="voicestudio",',
          '    config={',
          '        "mcp_server_type": "streamable_http",',
          `        "server_url": ${q(ctx.mcpUrl)},`,
          '        "custom_headers": HEADERS,',
          '    },',
          ')',
          'tools = client.mcp_servers.list_tools(server.id)  # attach the ones you want to an agent',
        ]),
    },
  },
  {
    name: 'Microsoft Agent Framework',
    url: 'https://learn.microsoft.com/agent-framework',
    category: 'frameworks',
    logo: logoMicrosoftAgentFramework,
    docs: 'https://learn.microsoft.com/en-us/agent-framework/agents/tools/local-mcp-tools',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install agent-framework', [
          'from agent_framework import Agent, MCPStreamableHTTPTool',
        ], [
          'voicestudio = MCPStreamableHTTPTool(',
          '    name="voicestudio",',
          `    url=${q(ctx.mcpUrl)},`,
          '    static_headers=HEADERS,',
          ')',
          'async with voicestudio, Agent(client=client, name="voice", instructions="...") as agent:',
          '    await agent.run("Say hello", tools=voicestudio)  # client: your chat client',
        ]),
    },
  },
  {
    name: 'FastMCP',
    url: 'https://gofastmcp.com',
    category: 'frameworks',
    logo: logoFastmcp,
    docs: 'https://gofastmcp.com/clients/transports',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install fastmcp', [
          'from fastmcp import Client',
          'from fastmcp.client.transports import StreamableHttpTransport',
        ], [
          `transport = StreamableHttpTransport(url=${q(ctx.mcpUrl)}, headers=HEADERS)`,
          'async with Client(transport) as client:',
          '    tools = await client.list_tools()',
        ]),
    },
  },
  {
    name: 'mcp-use',
    url: 'https://mcp-use.com',
    category: 'frameworks',
    logo: logoMcpUse,
    docs: 'https://docs.mcp-use.com/python/client/client-configuration',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install mcp-use', [
          'from mcp_use import MCPClient',
        ], [
          'client = MCPClient({"mcpServers": {"voicestudio": {',
          `    "url": ${q(ctx.mcpUrl)},`,
          '    "headers": HEADERS,',
          '}}})',
        ]),
    },
  },
  {
    name: 'CAMEL-AI',
    url: 'https://www.camel-ai.org',
    category: 'frameworks',
    logo: logoCamelAi,
    docs: 'https://docs.camel-ai.org/reference/camel.utils.mcp_client',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install camel-ai', [
          'from camel.toolkits.mcp_toolkit import MCPToolkit',
        ], [
          'config = {"mcpServers": {"voicestudio": {',
          `    "url": ${q(ctx.mcpUrl)},`,
          '    "headers": HEADERS,',
          '}}}',
          'async with MCPToolkit(config_dict=config) as toolkit:',
          '    tools = toolkit.get_tools()  # ChatAgent(model=..., tools=tools)',
        ]),
    },
  },
  {
    name: 'smolagents',
    url: 'https://huggingface.co/docs/smolagents',
    category: 'frameworks',
    logo: logoSmolagents,
    docs: 'https://huggingface.co/docs/smolagents/tutorials/tools',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install "smolagents[mcp]"', [
          'from smolagents import CodeAgent, MCPClient',
        ], [
          'params = {',
          `    "url": ${q(ctx.mcpUrl)},`,
          '    "transport": "streamable-http",',
          '    "headers": HEADERS,',
          '}',
          'with MCPClient(params) as tools:',
          '    agent = CodeAgent(tools=tools, model=model)  # model: your smolagents model',
        ]),
    },
  },
  {
    name: 'Griptape',
    url: 'https://www.griptape.ai',
    category: 'frameworks',
    logo: logoGriptape,
    docs: 'https://docs.griptape.ai/latest/reference/griptape/tools/mcp/sessions/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install "griptape[mcp]"', [
          'from griptape.tools.mcp import MCPTool',
        ], [
          'voicestudio = MCPTool(connection={',
          '    "transport": "streamable_http",',
          `    "url": ${q(ctx.mcpUrl)},`,
          '    "headers": HEADERS,',
          '})',
        ]),
    },
  },
  // ---- Agent frameworks and SDKs: TypeScript, JVM, voice ------------------
  {
    name: 'Vercel AI SDK',
    url: 'https://ai-sdk.dev',
    category: 'frameworks',
    logo: logoVercelAiSdk,
    docs: 'https://ai-sdk.dev/docs/ai-sdk-core/mcp-tools',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ts(ctx, 'npm i ai @ai-sdk/mcp', ["import { createMCPClient } from '@ai-sdk/mcp';"], [
          'const mcpClient = await createMCPClient({',
          '  transport: {',
          "    type: 'http',",
          `    url: ${q(ctx.mcpUrl)},`,
          '    headers: HEADERS,',
          '  },',
          '});',
          'const tools = await mcpClient.tools(); // pass to generateText / streamText',
        ]),
    },
  },
  {
    name: 'Mastra',
    url: 'https://mastra.ai',
    category: 'frameworks',
    logo: logoMastra,
    docs: 'https://mastra.ai/docs/mcp/overview',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ts(ctx, 'npm i @mastra/mcp@latest', ["import { MCPClient } from '@mastra/mcp';"], [
          'export const mcp = new MCPClient({',
          "  id: 'voicestudio',",
          '  servers: {',
          '    voicestudio: {',
          `      url: new URL(${q(ctx.mcpUrl)}),`,
          '      requestInit: { headers: HEADERS },',
          '    },',
          '  },',
          '});',
        ]),
    },
  },
  {
    name: 'VoltAgent',
    url: 'https://voltagent.dev',
    category: 'frameworks',
    logo: logoVoltagent,
    docs: 'https://voltagent.dev/docs/agents/mcp/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ts(ctx, 'npm i @voltagent/core', ["import { MCPConfiguration } from '@voltagent/core';"], [
          'const mcp = new MCPConfiguration({',
          '  servers: {',
          '    voicestudio: {',
          "      type: 'streamable-http',",
          `      url: ${q(ctx.mcpUrl)},`,
          '      requestInit: { headers: HEADERS },',
          '    },',
          '  },',
          '});',
          'const tools = await mcp.getTools(); // pass to your Agent',
        ]),
    },
  },
  {
    name: 'Genkit',
    url: 'https://genkit.dev',
    category: 'frameworks',
    logo: logoGenkit,
    docs: 'https://genkit.dev/docs/model-context-protocol/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ts(ctx, 'npm i genkit @genkit-ai/mcp', ["import { createMcpHost } from '@genkit-ai/mcp';"], [
          'const host = createMcpHost({',
          "  name: 'voicestudio',",
          '  mcpServers: {',
          '    voicestudio: {',
          `      url: ${q(ctx.mcpUrl)},`,
          '      requestInit: { headers: HEADERS },',
          '    },',
          '  },',
          '});',
        ]),
    },
  },
  {
    name: 'Cloudflare Agents',
    url: 'https://developers.cloudflare.com/agents/',
    category: 'frameworks',
    logo: logoCloudflareAgents,
    docs: 'https://developers.cloudflare.com/agents/api-reference/mcp-client-api/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        [
          ts(ctx, 'npm i agents', [], [
            `await this.addMcpServer('voicestudio', ${q(ctx.mcpUrl)}, {`,
            "  transport: { type: 'streamable-http', headers: HEADERS },",
            '});',
          ]),
        ].join('\n'),
    },
  },
  {
    name: 'LangChain4j',
    url: 'https://docs.langchain4j.dev',
    category: 'frameworks',
    logo: logoLangchain4j,
    docs: 'https://docs.langchain4j.dev/tutorials/mcp',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        [
          'McpTransport transport = StreamableHttpMcpTransport.builder()  // dev.langchain4j:langchain4j-mcp',
          `    .url(${q(ctx.mcpUrl)})`,
          '    .customHeaders(Map.of(',
          `        ${q(ctx.clientIdHeader)}, ${q(ctx.clientId)}${
            ctx.auth === 'bearer'
              ? `,\n        "Authorization", "Bearer " + System.getenv(${q(ctx.apiKeyEnv)})`
              : ''
          }))`,
          '    .build();',
          'McpClient mcpClient = DefaultMcpClient.builder()',
          '    .key("voicestudio")',
          '    .transport(transport)',
          '    .build();',
          '',
        ].join('\n'),
    },
  },
  {
    name: 'Quarkus LangChain4j',
    url: 'https://docs.quarkiverse.io/quarkus-langchain4j/dev/index.html',
    category: 'frameworks',
    logo: logoQuarkusLangchain4j,
    docs: 'https://docs.quarkiverse.io/quarkus-langchain4j/dev/mcp.html',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      file: 'src/main/resources/application.properties',
      render: (ctx) =>
        [
          'quarkus.langchain4j.mcp.voicestudio.transport-type=streamable-http',
          `quarkus.langchain4j.mcp.voicestudio.url=${ctx.mcpUrl}`,
          `quarkus.langchain4j.mcp.voicestudio.header.${ctx.clientIdHeader}=${ctx.clientId}`,
          ...(ctx.auth === 'bearer'
            ? [
                `quarkus.langchain4j.mcp.voicestudio.header.Authorization=Bearer \${${ctx.apiKeyEnv}}`,
              ]
            : []),
          '',
        ].join('\n'),
    },
  },
  {
    name: 'LiveKit Agents',
    url: 'https://livekit.io',
    category: 'frameworks',
    logo: logoLivekitAgents,
    docs: 'https://docs.livekit.io/agents/models/tts/kokoro.md',
    capabilities: ['speechApi'],
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        [
          ...(ctx.auth === 'bearer' ? ['import os'] : []),
          'from livekit.plugins import openai  # pip install "livekit-agents[openai]"',
          '',
          'tts = openai.TTS(',
          '    model="tts-1",',
          '    voice="alloy",  # or a VoiceStudio voice profile id',
          `    api_key=${ctx.auth === 'bearer' ? `os.environ[${q(ctx.apiKeyEnv)}]` : '"not-needed"'},`,
          `    base_url=${q(ctx.apiBase)},`,
          '    response_format="wav",',
          ')',
          '',
        ].join('\n'),
    },
  },
  {
    name: 'Pipecat',
    url: 'https://pipecat.ai',
    category: 'frameworks',
    logo: logoPipecat,
    docs: 'https://docs.pipecat.ai/api-reference/server/utilities/mcp/mcp.md',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install "pipecat-ai[mcp]"', [
          'from mcp.client.session_group import StreamableHttpParameters',
          'from pipecat.services.mcp_service import MCPClient',
        ], [
          'mcp = MCPClient(server_params=StreamableHttpParameters(',
          `    url=${q(ctx.mcpUrl)},`,
          '    headers=HEADERS,',
          '))',
          'tools = await mcp.tools()  # register with your LLM service',
        ]),
    },
  },
  {
    name: 'Apache Airflow',
    url: 'https://airflow.apache.org',
    category: 'automation',
    logo: logoApacheAirflow,
    docs: 'https://airflow.apache.org/docs/apache-airflow-providers-common-ai/stable/connections/mcp.html',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        [
          ...(ctx.auth === 'bearer' ? ['import os'] : []),
          'from airflow.models import Connection',
          'from airflow.providers.common.ai.operators.agent import AgentOperator',
          'from airflow.providers.common.ai.toolsets.mcp import MCPToolset  # pip install "apache-airflow-providers-common-ai[mcp]"',
          '',
          'connection = Connection(',
          '    conn_id="voicestudio_mcp",',
          '    conn_type="mcp",  # Streamable HTTP is the default transport',
          `    host=${q(ctx.mcpUrl)},`,
          ...(ctx.auth === 'bearer' ? [`    password=os.environ[${q(ctx.apiKeyEnv)}],  # sent as the Bearer token`] : []),
          ')',
          '',
          'AgentOperator(',
          '    task_id="voicestudio_agent",',
          '    prompt="...",',
          '    llm_conn_id="<your llm connection>",',
          '    toolsets=[MCPToolset(mcp_conn_id="voicestudio_mcp")],',
          ')',
          '',
        ].join('\n'),
    },
  },
  {
    name: 'Deepgram Voice Agent',
    url: 'https://deepgram.com',
    category: 'agents',
    logo: logoDeepgramVoiceAgent,
    docs: 'https://developers.deepgram.com/docs/voice-agent-tts-models',
    capabilities: ['speechApi'],
    shape: {
      kind: 'custom',
      language: 'json',
      render: (ctx) =>
        json({
          agent: {
            speak: {
              provider: { type: 'open_ai', model: 'tts-1', voice: 'alloy' },
              endpoint: {
                url: `${ctx.apiBase}/audio/speech`,
                headers:
                  ctx.auth === 'bearer'
                    ? { authorization: `Bearer <${ctx.apiKeyEnv}>` }
                    : {},
              },
            },
          },
        }),
    },
  },
  // ---- Agent builders and LLM-app platforms --------------------------------
  {
    name: 'Dify',
    url: 'https://dify.ai',
    category: 'agents',
    logo: logoDify,
    docs: 'https://docs.dify.ai/en/use-dify/build/mcp',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ui(
          ctx,
          [
            'Open Integrations > Tools > MCP and add an MCP server (HTTP transport).',
            'Paste the Server URL below.',
            'Under Advanced Options > Custom Headers, add the headers below.',
          ],
          { headers: true },
        ),
    },
  },
  {
    name: 'Flowise',
    url: 'https://flowiseai.com',
    category: 'agents',
    logo: logoFlowise,
    docs: 'https://docs.flowiseai.com/tutorials/tools-and-mcp',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'json',
      render: (ctx) =>
        json({
          url: ctx.mcpUrl,
          headers: {
            [ctx.clientIdHeader]: ctx.clientId,
            ...(ctx.auth === 'bearer'
              ? { Authorization: `Bearer {{$vars.${ctx.apiKeyEnv}}}` }
              : {}),
          },
        }),
    },
  },
  {
    name: 'Langflow',
    url: 'https://langflow.org',
    category: 'agents',
    logo: logoLangflow,
    docs: 'https://docs.langflow.org/mcp-client',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ui(
          ctx,
          [
            'Add an MCP Tools component to your flow and choose the HTTP/SSE connection type.',
            'Paste the Server URL below.',
            'Add the headers below in the component Headers fields (global variables work for the key).',
          ],
          { headers: true },
        ),
    },
  },
  {
    name: 'Sim',
    url: 'https://sim.ai',
    category: 'agents',
    logo: logoSim,
    docs: 'https://docs.sim.ai/agents/mcp',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'json',
      render: (ctx) =>
        json({
          mcpServers: { voicestudio: { url: ctx.mcpUrl, headers: headerMap(ctx) } },
        }),
    },
  },
  {
    name: 'Microsoft Copilot Studio',
    url: 'https://www.microsoft.com/microsoft-copilot/microsoft-copilot-studio',
    category: 'agents',
    logo: logoMicrosoftCopilotStudio,
    docs: 'https://learn.microsoft.com/en-us/microsoft-copilot-studio/mcp-add-existing-server-to-agent',
    capabilities: mcp,
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Azure AI Foundry',
    url: 'https://azure.microsoft.com/products/ai-foundry',
    category: 'agents',
    logo: logoAzureAiFoundry,
    docs: 'https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/model-context-protocol',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        [
          'from azure.ai.projects.models import MCPTool  # pip install azure-ai-projects azure-identity',
          '',
          'CONNECTION_HEADERS = {  # store these in the Foundry project connection named below',
          `    ${q(ctx.clientIdHeader)}: ${q(ctx.clientId)},`,
          ...(ctx.auth === 'bearer' ? [`    "Authorization": "Bearer <${ctx.apiKeyEnv}>",`] : []),
          '}',
          '',
          'tool = MCPTool(',
          '    server_label="voicestudio",',
          `    server_url=${q(ctx.mcpUrl)},`,
          '    require_approval="always",',
          '    project_connection_id="<your-connection-name>",',
          ')',
          '',
        ].join('\n'),
    },
  },
  {
    name: 'Botpress',
    url: 'https://botpress.com',
    category: 'agents',
    logo: logoBotpress,
    docs: 'https://botpress.com/docs/viber/build/tools-and-integrations/',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Voiceflow',
    url: 'https://www.voiceflow.com',
    category: 'agents',
    logo: logoVoiceflow,
    docs: 'https://www.voiceflow.com/docs/documentation/build/tools/mcp-tool.md',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ui(
          ctx,
          [
            'Open Settings > MCP servers and choose Add MCP server.',
            'Enter a name and the Server URL below.',
            'Add the headers below under Headers, then use the server from an MCP step or an Agent step.',
          ],
          { headers: true, hosted: true },
        ),
    },
  },
  {
    name: 'Relevance AI',
    url: 'https://relevanceai.com',
    category: 'agents',
    logo: logoRelevanceAi,
    docs: 'https://relevanceai.com/docs/integrations/mcp/mcp-client',
    capabilities: mcp,
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Gumloop',
    url: 'https://www.gumloop.com',
    category: 'agents',
    logo: logoGumloop,
    docs: 'https://docs.gumloop.com/nodes/mcp/custom_mcp_servers.md',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ui(
          ctx,
          [
            'Open Customize > Connectors > Add Custom MCP > Connect MCP Server.',
            'Paste the Server URL below.',
            'Under Authentication enter your API key (sent as a Bearer token) and add the header below as the Additional Header. Anthropic models do not forward custom headers; use another model for this connector.',
          ],
          { headers: true, hosted: true },
        ),
    },
  },
  {
    name: 'Lindy',
    url: 'https://www.lindy.ai',
    category: 'agents',
    logo: logoLindy,
    docs: 'https://docs.lindy.ai/integrations/mcp.md',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ui(
          ctx,
          [
            'Open Integrations, choose MCP server and paste the link below.',
            `Under Advanced > Send as, pick a custom header named ${ctx.clientIdHeader} with the value below${
              ctx.auth === 'bearer' ? ', or Authorization (Bearer) for your API key' : ''
            }.`,
          ],
          { hosted: true, token: true },
        ).replace(
          'Server URL:',
          `Client id header: ${ctx.clientIdHeader}: ${ctx.clientId}\nMCP link:`,
        ),
    },
  },
  {
    name: 'Stack AI',
    url: 'https://www.stack-ai.com',
    category: 'agents',
    logo: logoStackAi,
    docs: 'https://docs.stackai.com/integrations/catalog/custom-mcp.md',
    capabilities: mcp,
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Vapi',
    url: 'https://vapi.ai',
    category: 'agents',
    logo: logoVapi,
    docs: 'https://docs.vapi.ai/tools/mcp',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'json',
      render: (ctx) =>
        json({
          type: 'mcp',
          server: { url: ctx.mcpUrl, headers: headerMap(ctx) },
          metadata: { protocol: 'shttp' },
        }),
    },
  },
  {
    name: 'Retell AI',
    url: 'https://www.retellai.com',
    category: 'agents',
    logo: logoRetellAi,
    docs: 'https://docs.retellai.com/build/single-multi-prompt/mcp',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ui(
          ctx,
          [
            'In your agent, choose Add MCP.',
            'Enter a name and the URL below (Retell blocks private addresses).',
            'Add the headers below under Headers.',
          ],
          { headers: true, hosted: true },
        ),
    },
  },
  {
    name: 'ElevenLabs Agents',
    url: 'https://elevenlabs.io/agents',
    category: 'agents',
    logo: logoElevenlabsAgents,
    docs: 'https://elevenlabs.io/docs/agents-platform/customization/mcp',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ui(
          ctx,
          [
            'Open the MCP server integrations page and choose Add Custom MCP Server.',
            'Enter a name, a description and the Server URL below.',
            'Add the headers below under HTTP Headers (or put your API key in Secret Token), then attach the server to an agent.',
          ],
          { headers: true, hosted: true },
        ),
    },
  },
  {
    name: 'Tines',
    url: 'https://www.tines.com',
    category: 'automation',
    logo: logoTines,
    docs: 'https://www.tines.com/university/builder-ai/mcp-server/use-tines-as-an-mcp-client/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ui(
          ctx,
          [
            'In an AI Agent action choose Add tool > Tines Tools > MCP > New MCP connection.',
            'Enter a server name and the Server URL below; keep the Streamable HTTP transport.',
            'Under Advanced options add the headers below (Credentials is sent as the Authorization header).',
          ],
          { headers: true, hosted: true },
        ),
    },
  },
  // ---- Workflow automation and low-code -----------------------------------
  {
    name: 'Zapier',
    url: 'https://zapier.com',
    category: 'automation',
    logo: logoZapier,
    docs: 'https://help.zapier.com/hc/en-us/articles/38777069364109',
    capabilities: mcp,
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Make',
    url: 'https://www.make.com',
    category: 'automation',
    logo: logoMake,
    docs: 'https://apps.make.com/mcp-client',
    capabilities: mcp,
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Pipedream',
    url: 'https://pipedream.com',
    category: 'automation',
    logo: logoPipedream,
    docs: 'https://pipedream.com/docs/http',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Activepieces',
    url: 'https://www.activepieces.com',
    category: 'automation',
    logo: logoActivepieces,
    docs: 'https://www.activepieces.com/pieces/http',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Windmill',
    url: 'https://www.windmill.dev',
    category: 'automation',
    logo: logoWindmill,
    docs: 'https://www.windmill.dev/docs/core_concepts/mcp.md',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ui(
          ctx,
          [
            'Create an MCP resource with a name, the endpoint URL below, an optional auth token and headers.',
            'Add the resource as a tool of an AI Agent step (HTTP streamable servers only).',
            'Self-hosted Windmill must set ALLOW_PRIVATE_MCP_SERVER_URLS to reach a loopback or LAN address.',
          ],
          { headers: true },
        ),
    },
  },
  {
    name: 'Kestra',
    url: 'https://kestra.io',
    category: 'automation',
    logo: logoKestra,
    docs: 'https://kestra.io/plugins/plugin-ai/tool/io.kestra.plugin.ai.tool.streamablehttpmcpclient',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'yaml',
      render: (ctx) =>
        [
          'tools:  # on an io.kestra.plugin.ai.agent.AIAgent task',
          '  - type: io.kestra.plugin.ai.tool.StreamableHttpMcpClient',
          `    url: ${q(ctx.mcpUrl)}`,
          '    headers:',
          `      ${ctx.clientIdHeader}: ${q(ctx.clientId)}`,
          ...(ctx.auth === 'bearer'
            ? [`      Authorization: "Bearer {{ secret('${ctx.apiKeyEnv}') }}"`]
            : []),
          '',
        ].join('\n'),
    },
  },
  {
    name: 'Retool',
    url: 'https://retool.com',
    category: 'automation',
    logo: logoRetool,
    docs: 'https://docs.retool.com/data-sources/guides/connect/mcp',
    capabilities: mcp,
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Appsmith',
    url: 'https://www.appsmith.com',
    category: 'automation',
    logo: logoAppsmith,
    docs: 'https://docs.appsmith.com/connect-data/reference/rest-api',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Budibase',
    url: 'https://budibase.com',
    category: 'automation',
    logo: logoBudibase,
    docs: 'https://docs.budibase.com/docs/rest',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'ToolJet',
    url: 'https://www.tooljet.com',
    category: 'automation',
    logo: logoTooljet,
    docs: 'https://docs.tooljet.com/docs/data-sources/restapi/',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Node-RED',
    url: 'https://nodered.org',
    category: 'automation',
    logo: logoNodeRed,
    docs: 'https://cookbook.nodered.org/http/get-binary-response',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Azure Logic Apps',
    url: 'https://azure.microsoft.com/products/logic-apps',
    category: 'automation',
    logo: logoAzureLogicApps,
    docs: 'https://learn.microsoft.com/en-us/azure/connectors/connectors-native-http',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Tray.ai',
    url: 'https://tray.ai',
    category: 'automation',
    logo: logoTrayAi,
    docs: 'https://tray.ai/documentation/connectors/core/http-client.md',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Workato',
    url: 'https://www.workato.com',
    category: 'automation',
    logo: logoWorkato,
    docs: 'https://docs.workato.com/en/mcp/genies-as-mcp-clients.html',
    capabilities: mcp,
    shape: { kind: 'mcpUi' },
  },
  {
    name: 'Google Apps Script',
    url: 'https://developers.google.com/apps-script',
    category: 'automation',
    logo: logoGoogleAppsScript,
    docs: 'https://developers.google.com/apps-script/reference/url-fetch/url-fetch-app',
    capabilities: speech,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        [
          'function speak() {',
          ...(ctx.auth === 'bearer'
            ? [
                `  const key = PropertiesService.getScriptProperties().getProperty(${q(ctx.apiKeyEnv)});`,
              ]
            : []),
          `  const response = UrlFetchApp.fetch(${q(`${ctx.apiBase}/audio/speech`)}, {`,
          "    method: 'post',",
          "    contentType: 'application/json',",
          ...(ctx.auth === 'bearer'
            ? ["    headers: { Authorization: 'Bearer ' + key },"]
            : []),
          '    payload: JSON.stringify({',
          "      model: 'tts-1',",
          "      voice: 'default',",
          "      input: 'Hello from VoiceStudio.',",
          "      response_format: 'wav',",
          '    }),',
          '  });',
          '  return response.getBlob(); // audio/wav',
          '}',
          '',
        ].join('\n'),
    },
  },
  {
    name: 'Rivet',
    url: 'https://rivet.ironcladapp.com',
    category: 'automation',
    logo: logoRivet,
    docs: 'https://rivet.ironcladapp.com/docs/node-reference/mcp-discovery',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        [
          '1. Enable the Node Executor in Rivet.',
          '2. Add an MCP Discovery node (and MCP Tool Call nodes) and choose the HTTP transport.',
          `3. Set the Server URL: ${ctx.mcpUrl}`,
          '',
          'Rivet does not send custom headers or authentication for HTTP MCP servers yet, so use it with a local VoiceStudio that does not require an API key.',
          '',
        ].join('\n'),
    },
  },
  // ---- Productivity, comms and home ---------------------------------------
  {
    name: 'Home Assistant',
    url: 'https://www.home-assistant.io',
    category: 'automation',
    logo: logoHomeAssistant,
    docs: 'https://www.home-assistant.io/integrations/mcp/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        [
          '1. Settings > Devices & services > Add integration > Model Context Protocol Client.',
          `2. Enter the URL: ${ctx.mcpUrl}`,
          '3. Open your conversation agent settings (cogwheel) > AI tools and select the VoiceStudio tools.',
          '',
          'The integration tries Streamable HTTP first. It cannot send custom headers: it works with a VoiceStudio endpoint that needs no API key, or with OAuth.',
          '',
        ].join('\n'),
    },
  },
  {
    name: 'Notion',
    url: 'https://www.notion.com',
    category: 'productivity',
    logo: logoNotion,
    docs: 'https://www.notion.com/help/mcp-connections-for-custom-agents',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ui(
          ctx,
          [
            'An admin enables Settings > Connections > Manage > Enable custom MCP servers (Business or Enterprise).',
            "Open the Custom Agent > Settings > Tools & Access > Add connection > Custom MCP server.",
            'Enter the URL below and choose header-based API key or bearer authentication.',
          ],
          { hosted: true, token: true },
        ),
    },
  },
  {
    name: 'Slack',
    url: 'https://slack.com',
    category: 'comms',
    logo: logoSlack,
    docs: 'https://docs.slack.dev/ai/slackbot-mcp-client/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'your Slack app manifest',
      render: (ctx) =>
        json({
          oauth_config: { scopes: { bot: ['mcp:connect'] } },
          mcp_servers: {
            voicestudio: {
              url: ctx.mcpUrl,
              auth_type: 'no_auth',
              description: 'VoiceStudio speech tools',
            },
          },
        }),
    },
  },
  {
    name: 'Linear',
    url: 'https://linear.app',
    category: 'productivity',
    logo: logoLinear,
    docs: 'https://linear.app/docs/connect-mcp-servers',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ui(
          ctx,
          [
            'Open Settings > Agent personalization > MCP connectors > + > Add custom MCP.',
            'Paste the Connector URL below.',
            'Under Advanced add the authentication headers below, then Add connector.',
          ],
          { headers: true, hosted: true },
        ),
    },
  },
  // ---- MCP gateways ---------------------------------------------------------
  {
    name: 'MetaMCP',
    url: 'https://metamcp.com',
    category: 'mcp',
    logo: logoMetamcp,
    docs: 'https://docs.metamcp.com/en/concepts/mcp-servers.md',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'json',
      render: (ctx) =>
        json({
          mcpServers: {
            voicestudio: {
              type: 'streamable_http',
              url: ctx.mcpUrl,
              headers: { [ctx.clientIdHeader]: ctx.clientId },
              ...(ctx.auth === 'bearer' ? { bearerToken: `<${ctx.apiKeyEnv}>` } : {}),
              description: 'VoiceStudio',
            },
          },
        }),
    },
  },
  {
    name: 'MCPJungle',
    url: 'https://mcpjungle.com',
    category: 'mcp',
    logo: logoMcpjungle,
    docs: 'https://docs.mcpjungle.com/guides/register-http-servers.md',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'voicestudio.json (then: mcpjungle register -c voicestudio.json)',
      render: (ctx) =>
        json({
          name: 'voicestudio',
          transport: 'streamable_http',
          url: ctx.mcpUrl,
          headers: { [ctx.clientIdHeader]: ctx.clientId },
          ...(ctx.auth === 'bearer' ? { bearer_token: `<${ctx.apiKeyEnv}>` } : {}),
        }),
    },
  },
  {
    name: 'IBM ContextForge',
    url: 'https://ibm.github.io/mcp-context-forge/',
    category: 'mcp',
    logo: logoIbmContextforge,
    docs: 'https://ibm.github.io/mcp-context-forge/using/multi-auth-headers/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'the body of POST /admin/gateways (or the Admin UI: Gateways, Custom Headers)',
      render: (ctx) =>
        json({
          name: 'voicestudio',
          url: ctx.mcpUrl,
          auth_type: 'authheaders',
          auth_headers: Object.entries(headerMap(ctx)).map(([key, value]) => ({ key, value })),
        }),
    },
  },
  {
    name: 'Portkey',
    url: 'https://portkey.ai',
    category: 'mcp',
    logo: logoPortkey,
    docs: 'https://portkey.ai/docs/product/mcp-gateway/authentication/custom-auth',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'the MCP registry entry for VoiceStudio',
      render: (ctx) =>
        json({
          url: ctx.mcpUrl,
          mcp_integration_details: {
            transport: 'http',
            auth_type: 'custom',
            configurations: { headers: headerMap(ctx) },
          },
        }),
    },
  },
  {
    name: 'Claude Agent SDK',
    url: 'https://code.claude.com/docs/en/agent-sdk/overview',
    category: 'frameworks',
    logo: logoClaudeAgentSdk,
    docs: 'https://code.claude.com/docs/en/agent-sdk/mcp',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ts(ctx, 'npm install @anthropic-ai/claude-agent-sdk', [
          "import { query } from '@anthropic-ai/claude-agent-sdk';",
        ], [
          'for await (const message of query({',
          "  prompt: 'Use the voicestudio tools to say hello.',",
          '  options: {',
          '    mcpServers: {',
          '      voicestudio: {',
          "        type: 'http',  // Streamable HTTP",
          `        url: ${q(ctx.mcpUrl)},`,
          '        headers: HEADERS,',
          '      },',
          '    },',
          "    allowedTools: ['mcp__voicestudio__*'],",
          '  },',
          '})) {',
          "  if (message.type === 'result' && message.subtype === 'success') console.log(message.result);",
          '}',
        ]),
    },
  },
  {
    name: 'OpenAI Agents JS',
    url: 'https://openai.github.io/openai-agents-js/',
    category: 'frameworks',
    logo: logoOpenaiAgentsJs,
    docs: 'https://openai.github.io/openai-agents-js/guides/mcp/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'text',
      render: (ctx) =>
        ts(ctx, 'npm install @openai/agents', [
          "import { Agent, run, MCPServerStreamableHttp } from '@openai/agents';",
        ], [
          'const mcpServer = new MCPServerStreamableHttp({',
          `  url: ${q(ctx.mcpUrl)},`,
          "  name: 'voicestudio',",
          '  requestInit: { headers: HEADERS },',
          '});',
          '',
          'await mcpServer.connect();',
          'try {',
          "  const agent = new Agent({ name: 'Assistant', mcpServers: [mcpServer] });",
          "  const result = await run(agent, 'Use the voicestudio tools to say hello.');",
          '  console.log(result.finalOutput);',
          '} finally {',
          '  await mcpServer.close();',
          '}',
        ]),
    },
  },
  {
    name: 'MCP Python SDK',
    url: 'https://py.sdk.modelcontextprotocol.io',
    category: 'mcp',
    logo: logoMcpPythonSdk,
    docs: 'https://py.sdk.modelcontextprotocol.io/client/transports/',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'python',
      render: (ctx) =>
        py(ctx, 'pip install "mcp>=2"', [
          'import httpx2',
          'from mcp import Client',
          'from mcp.client.streamable_http import streamable_http_client',
          'import asyncio',
        ], [
          'async def main() -> None:',
          '    async with httpx2.AsyncClient(',
          '        headers=HEADERS,',
          '        timeout=httpx2.Timeout(30.0, read=300.0),',
          '    ) as http_client:',
          `        transport = streamable_http_client(${q(ctx.mcpUrl)}, http_client=http_client)`,
          '        async with Client(transport) as client:',
          '            result = await client.list_tools()',
          '            print([tool.name for tool in result.tools])',
          '',
          'asyncio.run(main())',
        ]),
    },
  },
  {
    name: 'Agent Zero',
    url: 'https://github.com/agent0ai/agent-zero',
    category: 'agents',
    logo: logoAgentZero,
    docs: 'https://github.com/agent0ai/agent-zero/blob/main/docs/developer/mcp-configuration.md',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'json',
      file: 'Agent Zero Settings > MCP/A2A > External MCP Servers',
      render: (ctx) => json({ mcpServers: { voicestudio: { url: ctx.mcpUrl, headers: headerMap(ctx) } } }),
    },
  },
  {
    name: 'Nanobot',
    url: 'https://github.com/nanobot-ai/nanobot',
    category: 'agents',
    logo: logoNanobot,
    docs: 'https://github.com/nanobot-ai/nanobot#readme',
    capabilities: mcp,
    shape: {
      kind: 'custom',
      language: 'yaml',
      file: 'nanobot.yaml',
      render: (ctx) =>
        [
          'mcpServers:',
          '  voicestudio:',
          `    url: ${q(ctx.mcpUrl)}`,
          '    headers:',
          `      ${ctx.clientIdHeader}: ${q(ctx.clientId)}`,
          ...(ctx.auth === 'bearer'
            ? [`      Authorization: "Bearer \${${ctx.apiKeyEnv}}"`]
            : []),
          '',
        ].join('\n'),
    },
  },
  {
    name: 'Apache Camel',
    url: 'https://camel.apache.org',
    category: 'automation',
    logo: logoApacheCamel,
    docs: 'https://camel.apache.org/components/next/http-component.html',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Apache NiFi',
    url: 'https://nifi.apache.org',
    category: 'automation',
    logo: logoApacheNifi,
    docs: 'https://nifi.apache.org/components/org.apache.nifi.processors.standard.InvokeHTTP/',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Camunda',
    url: 'https://camunda.com',
    category: 'automation',
    logo: logoCamunda,
    docs: 'https://docs.camunda.io/docs/components/connectors/protocol/rest/',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Conductor OSS',
    url: 'https://conductor-oss.org',
    category: 'automation',
    logo: logoConductorOss,
    docs: 'https://conductor-oss.github.io/conductor/documentation/configuration/workflowdef/systemtasks/http-task.html',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Redpanda Connect',
    url: 'https://www.redpanda.com/connect',
    category: 'automation',
    logo: logoRedpandaConnect,
    docs: 'https://docs.redpanda.com/redpanda-connect/components/outputs/http_client/',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Argo Workflows',
    url: 'https://argoproj.github.io/workflows/',
    category: 'automation',
    logo: logoArgoWorkflows,
    docs: 'https://argo-workflows.readthedocs.io/en/latest/http-template/',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Ansible',
    url: 'https://www.ansible.com',
    category: 'automation',
    logo: logoAnsible,
    docs: 'https://docs.ansible.com/ansible/latest/collections/ansible/builtin/uri_module.html',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Jenkins',
    url: 'https://www.jenkins.io',
    category: 'automation',
    logo: logoJenkins,
    docs: 'https://plugins.jenkins.io/http_request/',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Google Cloud Workflows',
    url: 'https://cloud.google.com/workflows',
    category: 'automation',
    logo: logoGoogleCloudWorkflows,
    docs: 'https://cloud.google.com/workflows/docs/http-requests',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
  {
    name: 'Typebot',
    url: 'https://typebot.io',
    category: 'agents',
    logo: logoTypebot,
    docs: 'https://docs.typebot.io/editor/blocks/integrations/http-request',
    capabilities: speech,
    shape: { kind: 'httpApi' },
  },
];
