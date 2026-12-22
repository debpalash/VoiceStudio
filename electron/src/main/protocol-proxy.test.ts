// @vitest-environment node
import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import { expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ handle: vi.fn(), fetch: vi.fn() }));
vi.mock('electron', () => ({
  protocol: { handle: mocks.handle },
  net: { fetch: mocks.fetch },
}));
import { APP_ORIGIN, installAppProtocol } from './protocol';
import { removeTempDir } from './test-support/remove-temp-dir';

it('replaces caller origin with main-owned desktop identity on packaged API requests', async () => {
  mocks.fetch.mockResolvedValue(new Response('accepted'));
  installAppProtocol(
    () => 'http://127.0.0.1:3900',
    '/unused',
    () => ({
      'X-VoiceStudio-Desktop-Origin': APP_ORIGIN,
      Authorization: 'Bearer scoped-session',
    }),
  );
  const handler = mocks.handle.mock.calls[0][1];
  const response = await handler(
    new Request(`${APP_ORIGIN}/api/dub/ingest-url`, {
      method: 'POST',
      headers: {
        Origin: 'https://untrusted.example',
        Authorization: 'Bearer renderer-secret',
        'X-VoiceStudio-Desktop-Origin': 'app://forged',
      },
      body: '{}',
    }),
  );
  expect(await response.text()).toBe('accepted');
  const [url, options] = mocks.fetch.mock.calls[0];
  expect(url).toBe('http://127.0.0.1:3900/dub/ingest-url');
  expect(options.headers.get('origin')).toBeNull();
  expect(options.headers.get('x-voicestudio-desktop-origin')).toBe(APP_ORIGIN);
  expect(options.headers.get('authorization')).toBe('Bearer scoped-session');
});

it.each(['/dub/upload', '/convert'])('streams a local %s upload before the request body finishes (#3853)', async (route) => {
  let releaseTail!: () => void;
  const receivedHead = new Promise<void>((resolve) => {
    releaseTail = resolve;
  });
  const server = createServer(async (req, res) => {
    const chunks: Buffer[] = [];
    for await (const chunk of req) {
      chunks.push(chunk);
      releaseTail();
    }
    res.statusCode = 202;
    res.setHeader('content-type', 'application/json');
    res.end(
      JSON.stringify({
        body: Buffer.concat(chunks).toString(),
        authorization: req.headers.authorization,
        origin: req.headers['x-voicestudio-desktop-origin'],
        contentType: req.headers['content-type'],
        path: req.url,
      }),
    );
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  try {
    const address = server.address() as AddressInfo;
    installAppProtocol(
      () => `http://127.0.0.1:${address.port}`,
      '/unused',
      () => ({
        'X-VoiceStudio-Desktop-Origin': APP_ORIGIN,
        Authorization: 'Bearer scoped-session',
      }),
    );
    const handler = mocks.handle.mock.lastCall![1];
    const contentType = 'multipart/form-data; boundary=upload-test';
    const head =
      '--upload-test\r\nContent-Disposition: form-data; name="video"; filename="clip.mp4"\r\n\r\n';
    const tail = 'video bytes\r\n--upload-test--\r\n';
    const encoder = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      async start(controller) {
        controller.enqueue(encoder.encode(head));
        await receivedHead;
        controller.enqueue(encoder.encode(tail));
        controller.close();
      },
    });
    const response = await handler(
      new Request(`${APP_ORIGIN}/api${route}?test=1`, {
        method: 'POST',
        headers: { 'content-type': contentType, Authorization: 'Bearer renderer-secret' },
        body,
        duplex: 'half',
        signal: AbortSignal.timeout(2000),
      }),
    );
    expect(response.status).toBe(202);
    expect(await response.json()).toEqual({
      body: head + tail,
      authorization: 'Bearer scoped-session',
      origin: APP_ORIGIN,
      contentType,
      path: `${route}?test=1`,
    });
  } finally {
    server.closeAllConnections();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});

it('keeps remote dub uploads on the authenticated Electron transport', async () => {
  const backend = 'https://remote.example/voicestudio';
  mocks.fetch.mockResolvedValueOnce(new Response('remote accepted'));
  installAppProtocol(
    () => backend,
    '/unused',
    () => ({ Authorization: 'Bearer remote-session' }),
  );
  const handler = mocks.handle.mock.lastCall![1];
  const response = await handler(
    new Request(`${APP_ORIGIN}/api/dub/upload`, {
      method: 'POST',
      body: 'video bytes',
    }),
  );
  expect(await response.text()).toBe('remote accepted');
  const [url, options] = mocks.fetch.mock.lastCall!;
  expect(url).toBe(`${backend}/dub/upload`);
  expect(options.headers.get('authorization')).toBe('Bearer remote-session');
});

it('serves hashed renderer /assets/* with immutable Cache-Control and index.html with no-cache', async () => {
  const { mkdtempSync, mkdirSync, writeFileSync } = await import('node:fs');
  const { tmpdir } = await import('node:os');
  const { join } = await import('node:path');
  const root = mkdtempSync(join(tmpdir(), 'vs-proto-cache-'));
  try {
    mkdirSync(join(root, 'assets'), { recursive: true });
    writeFileSync(join(root, 'index.html'), '<!doctype html><div id="root"></div>');
    writeFileSync(join(root, 'assets', 'index-abc123.js'), 'console.log(1);');
    installAppProtocol(() => 'http://127.0.0.1:3900', root);
    const handler = mocks.handle.mock.lastCall![1];

    const assetRes = await handler(new Request(`${APP_ORIGIN}/assets/index-abc123.js`));
    expect(assetRes.status).toBe(200);
    expect(assetRes.headers.get('cache-control')).toBe('public, max-age=31536000, immutable');
    expect(await assetRes.text()).toBe('console.log(1);');

    const htmlRes = await handler(new Request(`${APP_ORIGIN}/`));
    expect(htmlRes.status).toBe(200);
    expect(htmlRes.headers.get('cache-control')).toBe('no-cache');
  } finally {
    removeTempDir(root);
  }
});

async function upload(handler: (request: Request) => Promise<Response>, signal?: AbortSignal) {
  return handler(
    new Request(`${APP_ORIGIN}/api/convert`, {
      method: 'POST',
      headers: { 'content-type': 'multipart/form-data; boundary=x' },
      body: '--x--',
      signal,
    }),
  );
}

async function withBackend(
  onRequest: Parameters<typeof createServer>[1],
  run: (handler: (request: Request) => Promise<Response>) => Promise<void>,
) {
  const server = createServer(onRequest);
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  try {
    const { port } = server.address() as AddressInfo;
    installAppProtocol(
      () => `http://127.0.0.1:${port}`,
      '/unused',
    );
    await run(mocks.handle.mock.lastCall![1]);
  } finally {
    server.closeAllConnections();
    server.close();
  }
}

// #4905: Node's fetch rejects after 300 s without response headers, and a
// conversion sends none until it is done. The upload must not depend on it.
it('waits for a slow upload response without the fetch header limit (#4905)', async () => {
  vi.stubGlobal('fetch', () =>
    Promise.reject(Object.assign(new TypeError('fetch failed'), { code: 'UND_ERR_HEADERS_TIMEOUT' })),
  );
  try {
    await withBackend(
      (req, res) => {
        req.resume();
        setTimeout(() => res.end('converted'), 50);
      },
      async (handler) => {
        const response = await upload(handler);
        expect(response.status).toBe(200);
        expect(await response.text()).toBe('converted');
      },
    );
  } finally {
    vi.unstubAllGlobals();
  }
});

it('says the connection was lost when the backend dies mid-upload request', async () => {
  await withBackend(
    (req) => {
      req.resume();
      req.on('end', () => req.socket.destroy());
    },
    async (handler) => {
      const response = await upload(handler);
      expect(response.status).toBe(503);
      expect(await response.json()).toMatchObject({ code: 'backend_connection_lost' });
    },
  );
});

it('cancels the backend request when the renderer cancels an upload', async () => {
  const controller = new AbortController();
  let closed!: () => void;
  const backendClosed = new Promise<void>((resolve) => {
    closed = resolve;
  });
  await withBackend(
    (req, res) => {
      req.resume();
      res.on('close', closed);
      req.on('end', () => controller.abort());
    },
    async (handler) => {
      expect((await upload(handler, controller.signal)).status).toBe(503);
      await backendClosed;
    },
  );
});

it('refuses to replay an upload at a redirect', async () => {
  await withBackend(
    (req, res) => {
      req.resume();
      res.writeHead(307, { location: 'http://example.invalid/' }).end();
    },
    async (handler) => {
      const response = await upload(handler);
      expect(response.status).toBe(503);
      expect(await response.json()).toEqual({ detail: 'Backend unreachable: unexpected redirect' });
    },
  );
});
