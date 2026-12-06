import {
  API_KEY_ENV,
  backendEndpoint,
  MCP_CLIENT_ID_HEADER,
  MCP_ENDPOINT,
  remoteAuth,
} from '../mcp-setup';
import type { IntegrationSetup, SetupBlock } from '../setup-registry';
import { integrationSlug } from '@shared/config/integration-catalog';
import type { ConnectorContext, ConnectorEntry } from './types';

const TAGLINES = {
  mcpJson: 'integrationCatalog.tagline.mcpClient',
  mcpRemote: 'integrationCatalog.tagline.mcpClient',
  mcpUi: 'integrationCatalog.tagline.mcpClient',
  httpApi: 'integrationCatalog.tagline.api',
  custom: 'integrationCatalog.tagline.mcpClient',
} as const;

/** Endpoints for `baseUrl`, or null when it cannot be exported safely. */
export function connectorContext(slug: string, baseUrl: string): ConnectorContext | null {
  const mcpUrl = backendEndpoint(baseUrl, MCP_ENDPOINT);
  const base = backendEndpoint(baseUrl, '');
  if (!mcpUrl || !base) return null;
  return {
    mcpUrl,
    baseUrl: base,
    apiBase: `${base}/v1`,
    clientId: slug,
    clientIdHeader: MCP_CLIENT_ID_HEADER,
    auth: remoteAuth(baseUrl),
    apiKeyEnv: API_KEY_ENV,
  };
}

function headers(ctx: ConnectorContext, envSyntax: 'plain' | 'env-prefix' = 'plain') {
  const ref = envSyntax === 'env-prefix' ? `\${env:${ctx.apiKeyEnv}}` : `\${${ctx.apiKeyEnv}}`;
  return {
    [ctx.clientIdHeader]: ctx.clientId,
    ...(ctx.auth === 'bearer' ? { Authorization: `Bearer ${ref}` } : {}),
  };
}

function blocksFor(entry: ConnectorEntry, ctx: ConnectorContext): SetupBlock[] | null {
  const shape = entry.shape;
  const json = (value: unknown) => JSON.stringify(value, null, 2);
  switch (shape.kind) {
    case 'mcpJson':
      return [
        {
          id: 'config',
          titleKey: 'integrationCatalog.block.clientConfig',
          hintKey: 'integrationCatalog.setupHint',
          hintValues: { file: shape.file },
          language: 'json',
          text: json({
            [shape.root]: {
              voicestudio: {
                ...(shape.type ? { type: shape.type } : {}),
                [shape.urlKey ?? 'url']: ctx.mcpUrl,
                headers: headers(ctx, shape.envSyntax),
              },
            },
          }),
        },
      ];
    case 'mcpRemote': {
      // mcp-remote refuses plain http to a non-loopback host unless told to.
      const args = ['-y', 'mcp-remote', ctx.mcpUrl, '--header', `${ctx.clientIdHeader}:${ctx.clientId}`];
      if (ctx.auth === 'insecure') args.push('--allow-http');
      if (ctx.auth === 'bearer') args.push('--header', 'Authorization:Bearer ${AUTH_HEADER_TOKEN}');
      return [
        {
          id: 'config',
          titleKey: 'integrationCatalog.block.mcpRemote',
          hintKey: 'integrationCatalog.mcpRemoteHint',
          hintValues: { file: shape.file },
          language: 'json',
          text: json({
            [shape.root ?? 'mcpServers']: {
              voicestudio: {
                command: 'npx',
                args,
                ...(ctx.auth === 'bearer'
                  ? { env: { AUTH_HEADER_TOKEN: `<${ctx.apiKeyEnv}>` } }
                  : {}),
              },
            },
          }),
        },
      ];
    }
    case 'mcpUi':
      return [
        {
          id: 'connector',
          titleKey: 'integrationCatalog.block.connectorUrl',
          hintKey: 'integrationCatalog.mcpUiHint',
          language: 'text',
          text: `${ctx.mcpUrl}\n`,
        },
      ];
    case 'httpApi':
      return [
        {
          id: 'base',
          titleKey: 'integrationCatalog.block.baseUrl',
          hintKey: 'integrationCatalog.httpApiHint',
          language: 'text',
          text: `${ctx.apiBase}\n`,
        },
        {
          id: 'speech',
          titleKey: 'integrationCatalog.block.speechCurl',
          language: 'shell',
          text: [
            `curl ${ctx.apiBase}/audio/speech \\`,
            ...(ctx.auth === 'bearer'
              ? [`  -H "Authorization: Bearer $${ctx.apiKeyEnv}" \\`]
              : []),
            '  -H "Content-Type: application/json" \\',
            '  -d \'{"model":"tts-1","voice":"default","input":"Hello from VoiceStudio.","response_format":"wav"}\' \\',
            '  --output speech.wav',
            '',
          ].join('\n'),
        },
      ];
    case 'custom': {
      const text = shape.render(ctx);
      if (text === null) return null;
      return [
        {
          id: 'config',
          titleKey: 'integrationCatalog.block.clientConfig',
          ...(shape.file
            ? { hintKey: 'integrationCatalog.setupHint', hintValues: { file: shape.file } }
            : {}),
          language: shape.language,
          text,
        },
      ];
    }
  }
}

/** The setup-registry entry for a connector. */
export function connectorSetup(entry: ConnectorEntry): IntegrationSetup {
  const slug = integrationSlug(entry.name);
  const mcp = entry.shape.kind !== 'httpApi';
  return {
    capabilities: entry.capabilities,
    taglineKey: TAGLINES[entry.shape.kind],
    docs: entry.docs,
    voiceBindings: mcp,
    blocks: (baseUrl) => {
      const ctx = connectorContext(slug, baseUrl);
      return ctx ? blocksFor(entry, ctx) : null;
    },
  };
}
