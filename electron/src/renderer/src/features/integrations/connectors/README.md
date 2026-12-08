# Directory connectors

Each entry in `coding.ts`, `assistants.ts` or `platforms.ts` becomes a card,
a detail page and copyable setup in the Integrations directory. Rules:

1. **Real and verified.** Only list a product that can actually use
   VoiceStudio today: it is an MCP client/host (Streamable HTTP natively, or
   stdio via `mcpRemote`), or a platform that makes HTTP requests (`httpApi`),
   or an SDK with MCP support (`custom` code). `docs` must be the vendor's own
   page that proves it. No guesses: if you cannot verify a config path or key,
   do not add the entry.
2. **Pick the honest shape.** Hosted apps that add connectors in a settings UI
   and call them from the vendor's servers (ChatGPT, claude.ai, Le Chat...) are
   `mcpUi`; they need VoiceStudio on public HTTPS. A desktop client that only
   launches local commands is `mcpRemote`. Native Streamable HTTP config files
   are `mcpJson` with the exact `root`, `urlKey` and `type` the client reads.
3. **Real logo.** Bundle the brand mark in
   `electron/src/shared/assets/integrations/<slug>.svg` (or `.png` / `.ico`,
   under 30 KB). Prefer Simple Icons 15.0.0 (CC0, e.g.
   `https://cdn.jsdelivr.net/npm/simple-icons@15.0.0/icons/<name>.svg`), else
   the vendor's official site icon. Never the generic placeholder. Record the
   source in `docs/integrations/directory-<batch>.md`.
4. **Slug ownership.** The slug is `integrationSlug(name)`. Do not reuse a
   slug that `setup-registry.ts` already hand-writes (`claude-code`, `cursor`,
   `codex-cli`, `model-context-protocol`, `voicestudio-api`, `docker`,
   `github-container-registry`, `openai-agents`, `twilio`, `n8n`). Names in
   `priority.ts` must produce exactly the slug listed there.
5. **No credentials.** Snippets come from `build.ts`; `custom` renderers must
   follow `ctx.auth` (reference `$OMNIVOICE_API_KEY` only when `bearer`, never
   a literal key; export no key when `insecure`). A client with no way to send
   the key sets `keyless: true`; its setup is withheld for a backend that needs
   one instead of copying a config that cannot connect.
6. **Translated walkthroughs.** Steps a user follows in an app's settings are
   i18n keys under `integrationCatalog.steps.*` (build them with `uiSetup` in
   `build.ts`), added to every locale. The copyable `text` holds only values
   (URLs, headers, config). A step that mentions the API key is shown only when
   `ctx.auth === 'bearer'`.
