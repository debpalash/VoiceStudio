// @vitest-environment node
import { EventEmitter } from 'node:events';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { PassThrough } from 'node:stream';
import type { get as httpsGet } from 'node:https';
import { expect, it, onTestFinished, vi } from 'vitest';
import {
  DownloadTooSlowError,
  HttpStatusError,
  RangeUnsupportedError,
  downloadSegmented,
  httpsRangeTransport,
  prefetchWheels,
} from './wheel-prefetch';

it('handles a runtime size-probe response reset after valid range headers', async () => {
  const response = Object.assign(new PassThrough(), {
    statusCode: 206,
    headers: { 'content-range': 'bytes 0-0/1000' },
    setTimeout: () => undefined,
  });
  const get = ((_url: unknown, _options: unknown, callback: (body: typeof response) => void) => {
    setImmediate(() => {
      callback(response);
      setImmediate(() => response.destroy(new Error('peer reset after headers')));
    });
    return Object.assign(new EventEmitter(), { setTimeout: () => undefined });
  }) as unknown as typeof httpsGet;
  const { probeSize, close } = httpsRangeTransport({}, get);
  try {
    expect(await probeSize('https://files.pythonhosted.org/runtime.whl', new AbortController().signal)).toBe(1000);
    await new Promise((resolve) => setTimeout(resolve, 20));
  } finally {
    close();
  }
});

it('preserves a response error for a body consumer that attaches after the reset', async () => {
  const reset = new Error('response reset before iterator handoff');
  let failed!: () => void;
  const failure = new Promise<void>((resolve) => { failed = resolve; });
  const response = Object.assign(new PassThrough(), {
    statusCode: 206,
    headers: { 'content-range': 'bytes 0-2/3' },
    setTimeout: () => undefined,
  });
  response.once('close', failed);
  const get = ((_url: unknown, _options: unknown, callback: (body: typeof response) => void) => {
    setImmediate(() => {
      callback(response);
      response.destroy(reset);
    });
    return Object.assign(new EventEmitter(), { setTimeout: () => undefined });
  }) as unknown as typeof httpsGet;
  const { transport, close } = httpsRangeTransport({}, get);
  try {
    const body = await transport('https://files.pythonhosted.org/runtime.whl', 0, 2, new AbortController().signal);
    await failure;
    await expect((async () => { for await (const _chunk of body) { /* Drain. */ } })()).rejects.toBe(reset);
  } finally {
    close();
  }
});

it.each([false, true])('never publishes an incomplete runtime wheel after a response failure (cancel=%s)', async (cancel) => {
  const root = await mkdtemp(join(tmpdir(), 'voice-wheel-response-'));
  const dest = join(root, 'runtime.whl');
  const data = Buffer.from('verified-runtime-wheel');
  const controller = new AbortController();
  const reset = new Error('response interrupted');
  let requests = 0;
  const get = ((_url: unknown, options: { headers: { Range: string }; signal: AbortSignal }, callback: (body: PassThrough) => void) => {
    const start = Number(/bytes=(\d+)-/.exec(options.headers.Range)![1]);
    const first = (requests += 1) === 1;
    const response = Object.assign(new PassThrough(), {
      statusCode: 206,
      headers: { 'content-range': `bytes ${start}-${data.length - 1}/${data.length}` },
      setTimeout: () => undefined,
    });
    options.signal.addEventListener('abort', () => response.destroy(options.signal.reason), { once: true });
    setImmediate(() => {
      callback(response);
      if (first) response.write(data.subarray(0, 3));
      setImmediate(() => {
        if (cancel) controller.abort(reset);
        else response.destroy(reset);
      });
    });
    return Object.assign(new EventEmitter(), { setTimeout: () => undefined });
  }) as unknown as typeof httpsGet;
  const { transport, close } = httpsRangeTransport({}, get);
  try {
    const attempt = downloadSegmented(dest, {
      urls: ['https://files.pythonhosted.org/runtime.whl'],
      sha256: createHash('sha256').update(data).digest('hex'), size: data.length,
      connections: 1, chunkBytes: data.length, transport,
      signal: controller.signal, retryDelayMs: 0,
    });
    await expect(attempt).rejects.toBe(reset);
    expect(existsSync(dest)).toBe(false);
  } finally {
    close();
    await rm(root, { recursive: true, force: true });
  }
});

it('fails a download that never receives a byte instead of looping (#4476)', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-wheel-stall-'));
  try {
    const hung = () => new Promise<never>(() => undefined);
    const logs: string[] = [];
    const started = Date.now();
    const wheels = ['a', 'b'].map((name) => ({
      name,
      version: '1',
      url: `https://files.pythonhosted.org/${name}.whl`,
      filename: `${name}.whl`,
      sha256: createHash('sha256').update(name).digest('hex'),
      size: 100 * 1024 ** 2,
    }));
    const transfers: Array<[string, number, number]> = [];
    const local = await prefetchWheels(wheels, {
      dir: root,
      connections: 4,
      transport: hung,
      signal: new AbortController().signal,
      stallMs: 100,
      freeBytes: async () => Infinity,
      log: (line) => logs.push(line),
      transfer: (name, received, total) => transfers.push([name, received, total]),
    });
    expect(local.size).toBe(0);
    expect(Date.now() - started).toBeLessThan(2_000);
    expect(logs.filter((l) => l.includes('stalled; skipping')).length).toBe(1);
    expect(logs.some((l) => l.includes('uv will download it instead'))).toBe(true);
    expect(transfers.filter(([, , total]) => total === 0).map(([name]) => name)).toEqual(['a', 'b']);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

it('aborts a size probe that stalls past the deadline (#4476)', async () => {
  let probeSignal: AbortSignal | undefined;
  const local = await prefetchWheels(
    [{ name: 'torch', version: '1', url: 'https://x.test/torch.whl', filename: 'torch.whl', sha256: 'a'.repeat(64), size: 0 }],
    {
      dir: join(tmpdir(), 'vs-probe-unused'),
      connections: 4,
      transport: async () => { throw new Error('not reached'); },
      probeSize: (_url, signal) => {
        probeSignal = signal;
        return new Promise<number>(() => {});
      },
      signal: new AbortController().signal,
      stallMs: 20,
      freeBytes: async () => Infinity,
    },
  );
  expect(local.size).toBe(0);
  expect(probeSignal?.aborted).toBe(true);
});

// Let the real file writes complete at any speed. Only simulated transfer
// time counts towards the watchdog, even on a busy build machine.
function useTransferClock() {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
  onTestFinished(() => { vi.useRealTimers(); });
}

/** Serves `data[start..end]` in `piece`-byte steps every `everyMs`, honouring the abort signal. */
function pacedTransport(data: Buffer, piece: number, everyMs: number) {
  return async (_url: string, start: number, end: number, signal: AbortSignal) =>
    (async function* () {
      for (let at = start; at <= end; at += piece) {
        if (vi.isFakeTimers()) vi.advanceTimersByTime(everyMs);
        else await new Promise((resolve) => setTimeout(resolve, everyMs));
        signal.throwIfAborted();
        yield data.subarray(at, Math.min(at + piece, end + 1));
      }
    })();
}

it('moves a trickling download to the next source instead of crawling for an hour (#4712)', async () => {
  useTransferClock();
  const root = await mkdtemp(join(tmpdir(), 'voice-wheel-slow-'));
  try {
    const data = Buffer.alloc(64 * 1024, 7);
    const slow = pacedTransport(data, 1, 10);
    const fast = pacedTransport(data, 16 * 1024, 1);
    const hosts: string[] = [];
    const switches: Array<[string, string]> = [];
    await downloadSegmented(join(root, 'torch.whl'), {
      urls: ['https://files.pythonhosted.org/torch.whl', 'https://mirrors.aliyun.com/torch.whl'],
      sha256: createHash('sha256').update(data).digest('hex'),
      size: data.length,
      connections: 2,
      chunkBytes: 16 * 1024,
      transport: (url, start, end, signal) => {
        hosts.push(new URL(url).host);
        return (url.includes('aliyun') ? fast : slow)(url, start, end, signal);
      },
      signal: new AbortController().signal,
      retryDelayMs: 0,
      stallMs: 10_000,
      slowWindowMs: 150,
      minBytesPerSecond: 50 * 1024,
      onSourceSwitch: (from, to) => switches.push([from, to]),
    });
    expect(switches).toEqual([['files.pythonhosted.org', 'mirrors.aliyun.com']]);
    expect(hosts).toContain('mirrors.aliyun.com');
    expect(existsSync(join(root, 'torch.whl'))).toBe(true);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

it('keeps a source that stays above the throughput floor (#4712)', async () => {
  useTransferClock();
  const root = await mkdtemp(join(tmpdir(), 'voice-wheel-steady-'));
  try {
    const data = Buffer.alloc(16 * 1024, 3);
    const switches: string[] = [];
    await downloadSegmented(join(root, 'torch.whl'), {
      urls: ['https://files.pythonhosted.org/torch.whl', 'https://mirrors.aliyun.com/torch.whl'],
      sha256: createHash('sha256').update(data).digest('hex'),
      size: data.length,
      connections: 1,
      chunkBytes: data.length,
      // ~25 KB/s against a 1 KB/s floor, spread over several windows.
      transport: pacedTransport(data, 256, 10),
      signal: new AbortController().signal,
      retryDelayMs: 0,
      stallMs: 10_000,
      slowWindowMs: 250,
      minBytesPerSecond: 1024,
      onSourceSwitch: (from) => switches.push(from),
    });
    expect(switches).toEqual([]);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

it('tries files.pythonhosted.org before the Auto fallback mirror (#4712)', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-wheel-fallback-'));
  try {
    const hosts: string[] = [];
    await prefetchWheels(
      [{
        name: 'torch', version: '1',
        url: 'https://files.pythonhosted.org/packages/ab/torch.whl', filename: 'torch.whl',
        sha256: 'a'.repeat(64), size: 100 * 1024 ** 2,
      }],
      {
        dir: root,
        connections: 2,
        transport: async (url) => {
          hosts.push(new URL(url).host);
          throw new RangeUnsupportedError(url);
        },
        signal: new AbortController().signal,
        fallbackMirror: 'https://mirrors.aliyun.com/pypi/packages/',
        freeBytes: async () => Infinity,
      },
    );
    expect([...new Set(hosts)]).toEqual(['files.pythonhosted.org', 'mirrors.aliyun.com']);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

it('fails the last source when it also trickles below the floor (#4712)', async () => {
  useTransferClock();
  const root = await mkdtemp(join(tmpdir(), 'voice-wheel-both-slow-'));
  try {
    const data = Buffer.alloc(64 * 1024, 5);
    const download = downloadSegmented(join(root, 'torch.whl'), {
      urls: ['https://files.pythonhosted.org/torch.whl', 'https://mirrors.aliyun.com/torch.whl'],
      sha256: createHash('sha256').update(data).digest('hex'),
      size: data.length,
      connections: 2,
      chunkBytes: 16 * 1024,
      // Both sources trickle a byte every 10 ms: the idle timer never trips.
      transport: pacedTransport(data, 1, 10),
      signal: new AbortController().signal,
      retryDelayMs: 0,
      stallMs: 10_000,
      slowWindowMs: 150,
      minBytesPerSecond: 50 * 1024,
    });
    const error = await download.catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(DownloadTooSlowError);
    expect((error as Error).message).toContain('mirrors.aliyun.com');
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}, 5_000);

it('stays with the fastest source when the line itself is slow', async () => {
  useTransferClock();
  const root = await mkdtemp(join(tmpdir(), 'voice-wheel-slow-line-'));
  try {
    const data = Buffer.from(Array.from({ length: 64 * 1024 }, (_, index) => index % 251));
    const [faster, slower] = [pacedTransport(data, 200, 10), pacedTransport(data, 100, 10)];
    const switches: string[] = [];
    // 20 and 10 KB/s: both below the 50 KB/s limit, both far from dead.
    await downloadSegmented(join(root, 'torch.whl'), {
      urls: ['https://files.pythonhosted.org/torch.whl', 'https://mirrors.aliyun.com/torch.whl'],
      sha256: createHash('sha256').update(data).digest('hex'),
      size: data.length,
      connections: 1,
      chunkBytes: 16 * 1024,
      transport: (url, start, end, signal) =>
        (url.includes('aliyun') ? slower : faster)(url, start, end, signal),
      signal: new AbortController().signal,
      retryDelayMs: 0,
      stallMs: 10_000,
      slowWindowMs: 250,
      minBytesPerSecond: 50 * 1024,
      onSourceSwitch: (_from, to) => switches.push(to),
    });
    expect((await readFile(join(root, 'torch.whl'))).equals(data)).toBe(true);
    expect(switches).toEqual(['mirrors.aliyun.com', 'files.pythonhosted.org']);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}, 10_000);

it('aborts peers still trickling from a source an HTTP error abandoned (#4712)', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-wheel-429-'));
  try {
    const data = Buffer.alloc(32 * 1024, 9);
    const slow = pacedTransport(data, 1, 10);
    const fast = pacedTransport(data, 16 * 1024, 1);
    const trickling: AbortSignal[] = [];
    await downloadSegmented(join(root, 'torch.whl'), {
      urls: ['https://files.pythonhosted.org/torch.whl', 'https://mirrors.aliyun.com/torch.whl'],
      sha256: createHash('sha256').update(data).digest('hex'),
      size: data.length,
      connections: 2,
      chunkBytes: 16 * 1024,
      transport: async (url, start, end, signal) => {
        if (url.includes('aliyun')) return fast(url, start, end, signal);
        if (start > 0) {
          await new Promise((resolve) => setTimeout(resolve, 30));
          throw new HttpStatusError(429, 'files.pythonhosted.org');
        }
        trickling.push(signal);
        return slow(url, start, end, signal);
      },
      signal: new AbortController().signal,
      retryDelayMs: 0,
      // Neither guard may rescue it: only the source switch can end the trickle.
      stallMs: 60_000,
      slowWindowMs: 60_000,
    });
    expect(trickling[0]?.aborted).toBe(true);
    expect(existsSync(join(root, 'torch.whl'))).toBe(true);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}, 5_000);

/** A server whose issuer is only known once the request brings `company`. */
function interceptedGet(code = 'UNABLE_TO_GET_ISSUER_CERT_LOCALLY') {
  const seen: Array<string[] | undefined> = [];
  const get = ((
    _url: unknown,
    options: { ca?: string[]; agent: { connectOpts?: { ca?: string[] } } },
    callback: (body: unknown) => void,
  ) => {
    seen.push(options.ca);
    // A proxy reached over HTTPS brings the same certificate as the server behind it.
    expect(options.agent.connectOpts?.ca).toEqual(options.ca);
    const request = Object.assign(new EventEmitter(), { setTimeout: () => undefined });
    setImmediate(() => {
      if (!options.ca?.includes('company')) {
        request.emit('error', Object.assign(new Error('refused'), { code }));
        return;
      }
      const response = Object.assign(new PassThrough(), {
        statusCode: 206,
        headers: { 'content-range': 'bytes 0-0/1000' },
        setTimeout: () => undefined,
      });
      callback(response);
      response.end('a');
    });
    return request;
  }) as unknown as typeof httpsGet;
  return { get, seen };
}

it('trusts the certificates of this computer when the issuer is unknown', async () => {
  const { get, seen } = interceptedGet();
  const lookup = vi.fn(() => ['built-in', 'company']);
  const { probeSize, close } = httpsRangeTransport({}, get, lookup);
  try {
    const signal = new AbortController().signal;
    const url = 'https://files.pythonhosted.org/runtime.whl';
    // Connections that failed side by side all recover, and later ones start with it.
    expect(await Promise.all([probeSize(url, signal), probeSize(url, signal)])).toEqual([
      1000, 1000,
    ]);
    expect(await probeSize(url, signal)).toBe(1000);
    expect(lookup).toHaveBeenCalledTimes(1);
    expect(seen.map(Boolean)).toEqual([false, false, true, true, true]);
  } finally {
    close();
  }
});

it.each(['UV_SYSTEM_CERTS', 'UV_NATIVE_TLS'])(
  'respects %s=0 the app was started with',
  async (name) => {
    vi.stubEnv(name, '0');
    onTestFinished(() => void vi.unstubAllEnvs());
    const { get, seen } = interceptedGet();
    const { probeSize, close } = httpsRangeTransport({}, get, () => ['company']);
    try {
      await expect(
        probeSize('https://files.pythonhosted.org/runtime.whl', new AbortController().signal),
      ).rejects.toThrow('refused');
      expect(seen).toEqual([undefined]);
    } finally {
      close();
    }
  },
);

it.each([
  ['the certificate is wrong in another way', {}, 'CERT_HAS_EXPIRED', ['company']],
  ['the user turned system certificates off', { UV_SYSTEM_CERTS: '0' }, undefined, ['company']],
  ['the user turned it off by its older name', { UV_NATIVE_TLS: 'false' }, undefined, ['company']],
  ['the computer does not know the issuer either', {}, undefined, ['other']],
  ['the computer has no certificates of its own', {}, undefined, undefined],
])('still refuses the server when %s', async (_reason, env, code, certificates) => {
  const { get, seen } = interceptedGet(code);
  const { probeSize, close } = httpsRangeTransport(env, get, () => certificates);
  try {
    await expect(
      probeSize('https://files.pythonhosted.org/runtime.whl', new AbortController().signal),
    ).rejects.toThrow('refused');
    expect(seen.length).toBeLessThanOrEqual(2);
  } finally {
    close();
  }
});
