// @vitest-environment node
import { createHash } from 'node:crypto';
import { EventEmitter } from 'node:events';
import { existsSync, readFileSync } from 'node:fs';
import { mkdir, mkdtemp, open, readFile, rm, writeFile } from 'node:fs/promises';
import type { get as httpsGet } from 'node:https';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { PassThrough, Readable } from 'node:stream';
import { fileURLToPath } from 'node:url';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  HttpStatusError,
  PREFETCH_MIN_BYTES,
  RangeUnsupportedError,
  chooseWheel,
  downloadSegmented,
  httpsRangeTransport,
  localizeLockUrls,
  lockedWheels,
  parseDryRun,
  planWheelPrefetch,
  prefetchConnections,
  prefetchWheels,
  wheelMatchesHost,
  type RangeTransport,
  type WheelHost,
} from './wheel-prefetch';

const LOCK = readFileSync(join(__dirname, '..', '..', '..', 'uv.lock'), 'utf8');
// The torch pin the real lock carries, so a torch bump does not break these
// lock-reading tests (the pin lives in pyproject's uv constraint-dependencies).
const TORCH = /"torch==([^"]+)"/.exec(
  readFileSync(join(__dirname, '..', '..', '..', 'pyproject.toml'), 'utf8'),
)![1];
const roots: string[] = [];
async function scratch(): Promise<string> {
  const root = await mkdtemp(join(tmpdir(), 'vs-prefetch-'));
  roots.push(root);
  return root;
}
afterEach(async () => {
  vi.unstubAllEnvs();
  await Promise.all(roots.splice(0).map((root) => rm(root, { recursive: true, force: true })));
});

const sha = (data: Buffer) => createHash('sha256').update(data).digest('hex');

/** Serves `data` by range, recording every request; `fail` can reject a request. */
function memoryTransport(
  data: Buffer,
  fail: (url: string, start: number, call: number) => Error | undefined = () => undefined,
) {
  const calls: Array<{ url: string; start: number; end: number }> = [];
  let active = 0;
  let peak = 0;
  const transport: RangeTransport = async (url, start, end) => {
    calls.push({ url, start, end });
    const error = fail(url, start, calls.length);
    if (error) throw error;
    active += 1;
    peak = Math.max(peak, active);
    await new Promise((resolve) => setTimeout(resolve, 2));
    const slice = data.subarray(start, end + 1);
    return (async function* () {
      try {
        yield slice.subarray(0, Math.ceil(slice.length / 2));
        yield slice.subarray(Math.ceil(slice.length / 2));
      } finally {
        active -= 1;
      }
    })();
  };
  return { transport, calls, peak: () => peak };
}

describe('locked wheel planning (#3411)', () => {
  it('reads every locked wheel with its hash, and a 0 size where the index gives none', () => {
    const wheels = lockedWheels(LOCK);
    const torch = wheels.find(
      (wheel) => wheel.filename === `torch-${TORCH}+cu128-cp311-cp311-win_amd64.whl`,
    );
    expect(torch).toMatchObject({ name: 'torch', version: `${TORCH}+cu128`, size: 0 });
    expect(torch!.sha256).toMatch(/^[0-9a-f]{64}$/);
    const cudnn = wheels.find((wheel) =>
      wheel.filename.startsWith('nvidia_cudnn_cu12-9.10.2.21-py3-none-manylinux_2_27_x86_64'),
    );
    expect(cudnn!.size).toBeGreaterThan(PREFETCH_MIN_BYTES);
  });

  it.each([
    ['torch-2.8.0+cu128-cp311-cp311-win_amd64.whl', 'win32', 'x64', true],
    ['torch-2.8.0+cu128-cp311-cp311-win_amd64.whl', 'win32', 'arm64', true],
    ['torch-2.8.0+cu128-cp312-cp312-win_amd64.whl', 'win32', 'x64', false],
    ['torch-2.8.0-cp311-cp311-manylinux_2_28_x86_64.whl', 'linux', 'x64', true],
    ['torch-2.8.0-cp311-cp311-manylinux_2_28_aarch64.whl', 'linux', 'x64', false],
    ['torch-2.8.0-cp311-cp311-manylinux_2_28_aarch64.whl', 'linux', 'arm64', true],
    ['x-1-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl', 'linux', 'x64', true],
    ['x-1-cp39-abi3-musllinux_1_2_x86_64.whl', 'linux', 'x64', false],
    ['x-1-cp39-abi3-win_amd64.whl', 'win32', 'x64', true],
    ['torch-2.8.0-cp311-none-macosx_11_0_arm64.whl', 'darwin', 'arm64', true],
    ['torch-2.8.0-cp311-none-macosx_11_0_arm64.whl', 'darwin', 'x64', false],
    ['six-1.16.0-py2.py3-none-any.whl', 'linux', 'x64', true],
  ] as const)('%s on %s %s: %s', (filename, platform, arch, expected) => {
    expect(wheelMatchesHost(filename, { platform, arch, pythonMinor: 11 })).toBe(expected);
  });

  it('plans only the large, uncached wheels uv named, one exact match each', () => {
    const output = [
      'Using CPython 3.11.16 interpreter at: C:\\runtime\\.python\\python.exe',
      `DEBUG Identified uncached distribution: torch==${TORCH}+cu128`,
      'DEBUG Identified uncached distribution: nvidia-cudnn-cu12==9.10.2.21',
      'DEBUG Identified uncached distribution: six==1.17.0',
      'DEBUG Registry requirement already cached: nvidia-cublas-cu12==12.8.4.1',
    ].join('\n');
    const plan = planWheelPrefetch(LOCK, output, { platform: 'win32', arch: 'x64' });
    expect(plan.map((wheel) => wheel.filename)).toEqual([
      `torch-${TORCH}+cu128-cp311-cp311-win_amd64.whl`,
      'nvidia_cudnn_cu12-9.10.2.21-py3-none-win_amd64.whl',
    ]);
    // Cached packages and anything uv did not name are never fetched.
    expect(plan.some((wheel) => wheel.name === 'nvidia-cublas-cu12')).toBe(false);
  });

  // The files `uv pip compile -v` selected for these versions on each macOS.
  it.each([
    ['14.6', 'macosx_14_0'],
    ['15.7.1', 'macosx_15_0'],
    ['26.2', 'macosx_26_0'],
    ['27.3', 'macosx_26_0'],
  ])('plans the files uv installs on macOS %s', (macVersion, metal) => {
    const lock = Object.entries({
      'mlx-metal==0.32.4': [
        'mlx_metal-0.32.4-py3-none-macosx_14_0_arm64.whl',
        'mlx_metal-0.32.4-py3-none-macosx_15_0_arm64.whl',
        'mlx_metal-0.32.4-py3-none-macosx_26_0_arm64.whl',
      ],
      'scipy==1.17.1': [
        'scipy-1.17.1-cp311-cp311-macosx_12_0_arm64.whl',
        'scipy-1.17.1-cp311-cp311-macosx_14_0_arm64.whl',
      ],
      'sherpa-onnx-core==1.13.6': [
        'sherpa_onnx_core-1.13.6-py3-none-macosx_10_15_universal2.whl',
        'sherpa_onnx_core-1.13.6-py3-none-macosx_11_0_arm64.whl',
      ],
      'torch==2.10.0': [
        'torch-2.10.0-2-cp311-none-macosx_11_0_arm64.whl',
        'torch-2.10.0-cp311-none-macosx_11_0_arm64.whl',
      ],
    });
    const text = lock
      .map(([pin, files]) => {
        const [name, version] = pin.split('==');
        const wheels = files.map(
          (file) =>
            `    { url = "https://files.example/${file}", hash = "sha256:${'0'.repeat(64)}", size = 80000000 },`,
        );
        return `[[package]]\nname = "${name}"\nversion = "${version}"\nwheels = [\n${wheels.join('\n')}\n]\n`;
      })
      .join('\n');
    const output = [
      'Using CPython 3.11.16',
      ...lock.map(([pin]) => `DEBUG Identified uncached distribution: ${pin}`),
    ].join('\n');
    const plan = planWheelPrefetch(text, output, { platform: 'darwin', arch: 'arm64', macVersion });
    expect(plan.map((wheel) => wheel.filename)).toEqual([
      `mlx_metal-0.32.4-py3-none-${metal}_arm64.whl`,
      'scipy-1.17.1-cp311-cp311-macosx_14_0_arm64.whl',
      'sherpa_onnx_core-1.13.6-py3-none-macosx_11_0_arm64.whl',
      'torch-2.10.0-2-cp311-none-macosx_11_0_arm64.whl',
    ]);
  });

  it('plans PyTorch from the real lock on a Mac', () => {
    const plan = planWheelPrefetch(
      LOCK,
      `Using CPython 3.11.16\nDEBUG Identified uncached distribution: torch==${TORCH}`,
      { platform: 'darwin', arch: 'arm64', macVersion: '15.7.1' },
    );
    expect(plan.map((wheel) => wheel.name)).toEqual(['torch']);
  });

  const pick = (host: Partial<WheelHost>, ...filenames: string[]) =>
    chooseWheel(
      filenames.map((filename) => ({
        name: 'x',
        version: '1',
        url: `https://files.example/${filename}`,
        filename,
        sha256: '0'.repeat(64),
        size: 1,
      })),
      { platform: 'darwin', arch: 'arm64', pythonMinor: 11, ...host },
    )?.filename;

  it('chooses the newest macOS level this Mac runs', () => {
    const levels = ['14', '15', '26'].map((major) => `x-1-py3-none-macosx_${major}_0_arm64.whl`);
    expect(pick({ macVersion: '14.6' }, ...levels)).toBe(levels[0]);
    expect(pick({ macVersion: '15.7.1' }, ...levels)).toBe(levels[1]);
    expect(pick({ macVersion: '27.3' }, ...levels)).toBe(levels[2]);
    expect(pick({ macVersion: '13.0' }, ...levels)).toBeUndefined();
    // Without the version the choice stays uv's.
    expect(pick({}, ...levels)).toBeUndefined();
  });

  it('chooses by Python tag, then processor, then build number', () => {
    const mac = { macVersion: '15.0' };
    expect(
      pick(
        mac,
        'x-1-cp39-abi3-macosx_11_0_arm64.whl',
        'x-1-cp311-abi3-macosx_11_0_arm64.whl',
        'x-1-py3-none-any.whl',
      ),
    ).toBe('x-1-cp311-abi3-macosx_11_0_arm64.whl');
    expect(
      pick(
        mac,
        'x-1-cp311-cp311-macosx_11_0_universal2.whl',
        'x-1-cp311-cp311-macosx_11_0_arm64.whl',
      ),
    ).toBe('x-1-cp311-cp311-macosx_11_0_arm64.whl');
    const builds = ['', '2-', '10-'].map((b) => `x-1-${b}cp311-none-macosx_11_0_arm64.whl`);
    expect(pick(mac, ...builds)).toBe(builds[2]);
  });

  it('ignores Python tags newer than the interpreter', () => {
    const closest = 'x-1-cp310-abi3-macosx_11_0_arm64.whl';
    expect(pick({ macVersion: '15.0' }, 'x-1-cp39.cp312-abi3-macosx_11_0_arm64.whl', closest)).toBe(
      closest,
    );
  });

  it('leaves unknown platform levels to uv even when one Python tag fits better', () => {
    expect(
      pick(
        { platform: 'linux', arch: 'x64' },
        'x-1-cp311-cp311-manylinux_2_34_x86_64.whl',
        'x-1-cp310-abi3-manylinux_2_17_x86_64.whl',
      ),
    ).toBeUndefined();
    expect(
      pick({}, 'x-1-cp311-cp311-macosx_26_0_arm64.whl', 'x-1-cp310-abi3-macosx_11_0_arm64.whl'),
    ).toBeUndefined();
  });

  it('leaves two Linux C library levels to uv', () => {
    expect(
      pick(
        { platform: 'linux', arch: 'x64' },
        'x-1-cp311-abi3-manylinux_2_28_x86_64.whl',
        'x-1-cp311-abi3-manylinux_2_34_x86_64.whl',
      ),
    ).toBeUndefined();
  });

  it('plans nothing when the dry run format is not recognised', () => {
    expect(
      planWheelPrefetch(LOCK, 'Would install 240 packages', {
        platform: 'win32',
        arch: 'x64',
        pythonMinor: 11,
      }),
    ).toEqual([]);
    expect(parseDryRun('')).toEqual({ pythonMinor: null, uncached: [] });
  });

  it('points only the fetched URLs at local files and keeps every hash', () => {
    const [wheel] = planWheelPrefetch(
      LOCK,
      `Identified uncached distribution: torch==${TORCH}+cu128`,
      { platform: 'win32', arch: 'x64', pythonMinor: 11 },
    );
    const local = localizeLockUrls(LOCK, new Map([[wheel!.url, 'file:///C:/rt/w/torch.whl']]));
    const hashes = (lock: string) => [...lock.matchAll(/\bhash = "([^"]+)"/g)].map((m) => m[1]);
    expect(hashes(local)).toEqual(hashes(LOCK));
    expect(local).toContain(`url = "file:///C:/rt/w/torch.whl", hash = "sha256:${wheel!.sha256}"`);
    const before = LOCK.split('\n');
    expect(local.split('\n').filter((line, index) => line !== before[index])).toHaveLength(1);
  });

  it('reads the connection count, where 0 or 1 turns the prefetch off', () => {
    expect(prefetchConnections(undefined)).toBe(8);
    expect(prefetchConnections('4')).toBe(4);
    expect(prefetchConnections('1')).toBe(1);
    expect(prefetchConnections('64')).toBe(16);
    expect(prefetchConnections('nope')).toBe(8);
  });
});

describe('segmented download (#3411)', () => {
  const data = Buffer.from(Array.from({ length: 10_000 }, (_, index) => index % 251));

  it('fetches byte ranges in parallel and verifies the pinned hash', async () => {
    const dir = await scratch();
    const { transport, calls, peak } = memoryTransport(data);
    const progress: number[] = [];
    await downloadSegmented(join(dir, 'w.whl'), {
      urls: ['https://example.test/w.whl'],
      sha256: sha(data),
      size: data.length,
      connections: 4,
      chunkBytes: 1_000,
      transport,
      signal: new AbortController().signal,
      onProgress: (received) => progress.push(received),
    });
    expect((await readFile(join(dir, 'w.whl'))).equals(data)).toBe(true);
    expect(calls).toHaveLength(10);
    expect(peak()).toBeGreaterThan(1);
    expect(progress.at(-1)).toBe(data.length);
    expect(existsSync(join(dir, 'w.whl.part.json'))).toBe(false);
  });

  it('resumes the chunks an interrupted attempt finished', async () => {
    const dir = await scratch();
    const dest = join(dir, 'w.whl');
    const broken = memoryTransport(data, (_url, start) =>
      start >= 6_000 ? Object.assign(new Error('reset'), { code: 'ECONNRESET' }) : undefined,
    );
    await expect(
      downloadSegmented(dest, {
        urls: ['https://example.test/w.whl'],
        sha256: sha(data),
        size: data.length,
        connections: 1,
        chunkBytes: 1_000,
        transport: broken.transport,
        signal: new AbortController().signal,
        retryDelayMs: 1,
      }),
    ).rejects.toThrow('reset');
    const resumed = memoryTransport(data);
    await downloadSegmented(dest, {
      urls: ['https://example.test/w.whl'],
      sha256: sha(data),
      size: data.length,
      connections: 2,
      chunkBytes: 1_000,
      transport: resumed.transport,
      signal: new AbortController().signal,
    });
    expect(resumed.calls.map((call) => call.start).sort((a, b) => a - b)).toEqual([
      6_000, 7_000, 8_000, 9_000,
    ]);
    expect((await readFile(dest)).equals(data)).toBe(true);
  });

  /** Every connection delivers `limit` bytes of its range and then drops. */
  function droppingTransport(limit: number) {
    const starts: number[] = [];
    let sent = 0;
    const transport: RangeTransport = async (_url, start, end) => {
      starts.push(start);
      return (async function* () {
        const piece = data.subarray(start, Math.min(end + 1, start + limit));
        sent += piece.length;
        yield piece;
        if (start + limit <= end) throw Object.assign(new Error('reset'), { code: 'ECONNRESET' });
      })();
    };
    return { transport, starts, sent: () => sent };
  }

  it('finishes on a line that never carries a whole chunk', async () => {
    const dir = await scratch();
    const { transport, sent } = droppingTransport(300);
    const progress: number[] = [];
    await downloadSegmented(join(dir, 'w.whl'), {
      urls: ['https://example.test/w.whl'],
      sha256: sha(data),
      size: data.length,
      connections: 2,
      chunkBytes: 5_000,
      transport,
      signal: new AbortController().signal,
      retryDelayMs: 0,
      onProgress: (received) => progress.push(received),
    });
    expect((await readFile(join(dir, 'w.whl'))).equals(data)).toBe(true);
    // Nothing that arrived was fetched twice, and progress never went back.
    expect(sent()).toBe(data.length);
    expect(progress).toEqual([...progress].sort((a, b) => a - b));
  });

  it('continues inside a chunk after setup was closed', async () => {
    const dir = await scratch();
    const stop = new AbortController();
    const options = {
      urls: ['https://example.test/w.whl'],
      sha256: sha(data),
      size: data.length,
      connections: 1,
      chunkBytes: 5_000,
      retryDelayMs: 0,
    };
    await expect(
      downloadSegmented(join(dir, 'w.whl'), {
        ...options,
        transport: async (_url, start) =>
          (async function* () {
            yield data.subarray(start, start + 1_234);
            stop.abort(new Error('closed'));
            throw new Error('closed');
          })(),
        signal: stop.signal,
      }),
    ).rejects.toThrow('closed');
    const resumed = memoryTransport(data);
    await downloadSegmented(join(dir, 'w.whl'), {
      ...options,
      transport: resumed.transport,
      signal: new AbortController().signal,
    });
    expect(resumed.calls.map((call) => call.start)).toEqual([1_234, 5_000]);
    expect((await readFile(join(dir, 'w.whl'))).equals(data)).toBe(true);
  });

  it('stores the rest when the disk takes only part of a write', async () => {
    const dir = await scratch();
    const probe = await open(join(dir, 'probe'), 'w');
    const prototype = Object.getPrototypeOf(probe) as typeof probe;
    await probe.close();
    const write = prototype.write as (...args: unknown[]) => Promise<{ bytesWritten: number }>;
    const short = vi.spyOn(prototype, 'write').mockImplementation(function (
      this: unknown,
      ...args: unknown[]
    ) {
      const [buffer, offset, length, position] = args as [Buffer, number, number, number];
      return write.call(this, buffer, offset, Math.min(length, 700), position);
    } as never);
    try {
      await downloadSegmented(join(dir, 'w.whl'), {
        urls: ['https://example.test/w.whl'],
        sha256: sha(data),
        size: data.length,
        connections: 2,
        chunkBytes: 5_000,
        transport: memoryTransport(data).transport,
        signal: new AbortController().signal,
      });
      expect(short).toHaveBeenCalled();
    } finally {
      short.mockRestore();
    }
    expect((await readFile(join(dir, 'w.whl'))).equals(data)).toBe(true);
  });

  it('ignores impossible positions in a damaged record', async () => {
    const dir = await scratch();
    const dest = join(dir, 'w.whl');
    await writeFile(`${dest}.part`, Buffer.alloc(data.length));
    const partial = { 0: 5_000, 1: -3, 7: 10, x: 4 };
    const record = { url: 'https://example.test/w.whl', sha256: sha(data), size: data.length };
    await writeFile(
      `${dest}.part.json`,
      JSON.stringify({ ...record, chunkBytes: 5_000, done: [], partial }),
    );
    const { transport, calls } = memoryTransport(data);
    await downloadSegmented(dest, {
      urls: [record.url],
      sha256: record.sha256,
      size: data.length,
      connections: 1,
      chunkBytes: 5_000,
      transport,
      signal: new AbortController().signal,
    });
    expect(calls.map((call) => call.start)).toEqual([0, 5_000]);
  });

  it('moves from a mirror that cannot serve the file to the origin', async () => {
    const dir = await scratch();
    const { transport, calls } = memoryTransport(data);
    const refusing: RangeTransport = (url, start, end, signal) =>
      url.includes('mirror')
        ? Promise.reject(new RangeUnsupportedError(url))
        : transport(url, start, end, signal);
    await downloadSegmented(join(dir, 'w.whl'), {
      urls: ['https://mirror.test/w.whl', 'https://origin.test/w.whl'],
      sha256: sha(data),
      size: data.length,
      connections: 3,
      chunkBytes: 2_500,
      transport: refusing,
      signal: new AbortController().signal,
    });
    expect(calls.every((call) => call.url.includes('origin'))).toBe(true);
    expect((await readFile(join(dir, 'w.whl'))).equals(data)).toBe(true);
  });

  it('moves on from a source that refuses every connection', async () => {
    const dir = await scratch();
    const { transport, calls } = memoryTransport(data, (url) =>
      url.includes('blocked') ? new Error('connect ECONNREFUSED') : undefined,
    );
    const onSourceSwitch = vi.fn();
    await downloadSegmented(join(dir, 'w.whl'), {
      urls: ['https://blocked.test/w.whl', 'https://mirror.test/w.whl'],
      sha256: sha(data),
      size: data.length,
      connections: 3,
      chunkBytes: 2_500,
      retryDelayMs: 1,
      transport,
      signal: new AbortController().signal,
      onSourceSwitch,
    });
    expect((await readFile(join(dir, 'w.whl'))).equals(data)).toBe(true);
    expect(onSourceSwitch.mock.calls).toEqual([['blocked.test', 'mirror.test']]);
    expect(calls.filter((call) => call.url.includes('mirror')).length).toBeGreaterThan(0);
  });

  it.each([
    'DEPTH_ZERO_SELF_SIGNED_CERT',
    'INVALID_CA',
    'UNABLE_TO_DECRYPT_CERT_SIGNATURE',
    'ERR_TLS_CERT_ALTNAME_INVALID',
  ])('does not move to another source on the certificate error %s', async (code) => {
    const dir = await scratch();
    const { transport, calls } = memoryTransport(data, (url) =>
      url.includes('forged') ? Object.assign(new Error('bad certificate'), { code }) : undefined,
    );
    await expect(
      downloadSegmented(join(dir, 'w.whl'), {
        urls: ['https://forged.test/w.whl', 'https://mirror.test/w.whl'],
        sha256: sha(data),
        size: data.length,
        connections: 1,
        retryDelayMs: 1,
        transport,
        signal: new AbortController().signal,
      }),
    ).rejects.toThrow('bad certificate');
    expect(calls).toHaveLength(1);
  });

  it('names the new source before it sends anything', async () => {
    const dir = await scratch();
    const stop = new AbortController();
    const hosts: string[] = [];
    await expect(
      downloadSegmented(join(dir, 'w.whl'), {
        urls: ['https://blocked.test/w.whl', 'https://silent.test/w.whl'],
        sha256: sha(data),
        size: data.length,
        connections: 1,
        retryDelayMs: 1,
        transport: async (url) => {
          if (url.includes('blocked')) throw new HttpStatusError(404, 'blocked.test');
          stop.abort(new Error('still silent'));
          throw new Error('still silent');
        },
        signal: stop.signal,
        onProgress: (_received, host) => hosts.push(host),
      }),
    ).rejects.toThrow('still silent');
    expect(hosts).toEqual(['blocked.test', 'silent.test']);
  });

  it('gives a connection its full tries on the source another one moved to', async () => {
    const dir = await scratch();
    let secondOnMirror = 0;
    const transport: RangeTransport = async (url, start, end) => {
      if (url.includes('blocked')) {
        if (start !== 0) throw new Error('reset');
        // By now the second connection has used up most of its tries here.
        await new Promise((resolve) => setTimeout(resolve, 60));
        throw new HttpStatusError(404, 'blocked.test');
      }
      if (start !== 0 && secondOnMirror++ < 2) throw new Error('reset');
      return Readable.from([data.subarray(start, end + 1)]);
    };
    const progress = vi.fn();
    await downloadSegmented(join(dir, 'w.whl'), {
      urls: ['https://blocked.test/w.whl', 'https://mirror.test/w.whl'],
      sha256: sha(data),
      size: data.length,
      connections: 2,
      chunkBytes: Math.ceil(data.length / 2),
      retryDelayMs: 20,
      transport,
      signal: new AbortController().signal,
      onProgress: progress,
    });
    expect((await readFile(join(dir, 'w.whl'))).equals(data)).toBe(true);
    expect(progress.mock.calls[0]![1]).toBe('blocked.test');
    expect(progress.mock.lastCall![1]).toBe('mirror.test');
  });

  it('deletes a file that does not match the lock instead of handing it to uv', async () => {
    const dir = await scratch();
    const { transport } = memoryTransport(data);
    await expect(
      downloadSegmented(join(dir, 'w.whl'), {
        urls: ['https://example.test/w.whl'],
        sha256: '0'.repeat(64),
        size: data.length,
        connections: 2,
        chunkBytes: 4_000,
        transport,
        signal: new AbortController().signal,
      }),
    ).rejects.toThrow('does not match the hash');
    expect(existsSync(join(dir, 'w.whl'))).toBe(false);
    expect(existsSync(join(dir, 'w.whl.part'))).toBe(false);
  });

  it('stops at once when setup is cancelled', async () => {
    const dir = await scratch();
    const controller = new AbortController();
    const { transport } = memoryTransport(data, (_url, _start, call) => {
      if (call === 2) controller.abort(new Error('cancelled'));
      return undefined;
    });
    await expect(
      downloadSegmented(join(dir, 'w.whl'), {
        urls: ['https://example.test/w.whl'],
        sha256: sha(data),
        size: data.length,
        connections: 1,
        chunkBytes: 1_000,
        transport,
        signal: controller.signal,
      }),
    ).rejects.toThrow('cancelled');
    expect(existsSync(join(dir, 'w.whl'))).toBe(false);
  });
});

describe('prefetching planned wheels (#3411)', () => {
  const data = Buffer.alloc(PREFETCH_MIN_BYTES + 5, 7);
  const wheel = {
    name: 'torch',
    version: '2.8.0+cu128',
    url: 'https://download-r2.pytorch.org/whl/cu128/torch-2.8.0%2Bcu128-cp311-cp311-win_amd64.whl',
    filename: 'torch-2.8.0+cu128-cp311-cp311-win_amd64.whl',
    sha256: sha(data),
    size: 0,
  };

  it('measures an unsized wheel, fetches it and maps its lock URL to the local file', async () => {
    const dir = join(await scratch(), 'prefetch');
    const { transport } = memoryTransport(data);
    const log = vi.fn();
    const transfer = vi.fn();
    const local = await prefetchWheels([wheel], {
      dir,
      connections: 8,
      transport,
      probeSize: async () => data.length,
      signal: new AbortController().signal,
      chunkBytes: 16 * 1024 ** 2,
      log,
      transfer,
    });
    const fileUrl = local.get(wheel.url)!;
    expect(fileUrl).toMatch(/^file:\/\/.*torch-2\.8\.0%2Bcu128-cp311-cp311-win_amd64\.whl$/);
    expect(sha(await readFile(fileURLToPath(fileUrl)))).toBe(wheel.sha256);
    expect(transfer).toHaveBeenLastCalledWith(
      'torch',
      data.length,
      data.length,
      new URL(wheel.url).host,
    );
    expect(log).toHaveBeenCalledWith(expect.stringContaining('over 8 connections'));
    for (const [line] of log.mock.calls) expect(line).not.toMatch(/^Download(ing|ed)\b/);
  });

  it('keeps the parts of wheels the lock still names but this pass leaves out', async () => {
    const dir = join(await scratch(), 'prefetch');
    const other = 'ab12'.repeat(16);
    const parts = join(dir, other.slice(0, 16));
    const stale = join(dir, 'cd34'.repeat(4));
    await mkdir(parts, { recursive: true });
    await mkdir(stale);
    await prefetchWheels([{ ...wheel, size: data.length }], {
      dir,
      connections: 8,
      transport: memoryTransport(data).transport,
      signal: new AbortController().signal,
      chunkBytes: 16 * 1024 ** 2,
      lockText: `hash = "sha256:${other}"`,
    });
    expect(existsSync(parts)).toBe(true);
    expect(existsSync(stale)).toBe(false);
  });

  it('leaves a wheel to uv when its download fails, and withdraws its progress', async () => {
    const dir = join(await scratch(), 'prefetch');
    const transport: RangeTransport = (url) => Promise.reject(new RangeUnsupportedError(url));
    const log = vi.fn();
    const transfer = vi.fn();
    const local = await prefetchWheels([{ ...wheel, size: data.length }], {
      dir,
      connections: 8,
      transport,
      signal: new AbortController().signal,
      log,
      transfer,
    });
    expect(local.size).toBe(0);
    expect(transfer).toHaveBeenLastCalledWith('torch', 0, 0);
    expect(log).toHaveBeenCalledWith(expect.stringContaining('uv will download it instead'));
  });

  it('skips the prefetch when the disk cannot hold the wheels until uv installs them', async () => {
    const transport = vi.fn<RangeTransport>();
    const local = await prefetchWheels([{ ...wheel, size: data.length }], {
      dir: join(await scratch(), 'prefetch'),
      connections: 8,
      transport,
      signal: new AbortController().signal,
      reserveBytes: 10,
      freeBytes: async () => data.length,
    });
    expect(local.size).toBe(0);
    expect(transport).not.toHaveBeenCalled();
  });

  it('reuses a wheel an earlier attempt finished and drops wheels the lock no longer needs', async () => {
    const dir = join(await scratch(), 'prefetch');
    const first = memoryTransport(data);
    const options = {
      dir,
      connections: 4,
      signal: new AbortController().signal,
      chunkBytes: 32 * 1024 ** 2,
    };
    await prefetchWheels([{ ...wheel, size: data.length }], {
      ...options,
      transport: first.transport,
    });
    const stale = join(dir, 'stale0000000000');
    await writeFile(stale, 'old');
    const second = memoryTransport(data);
    const local = await prefetchWheels([{ ...wheel, size: data.length }], {
      ...options,
      transport: second.transport,
    });
    expect(second.calls).toHaveLength(0);
    expect(local.size).toBe(1);
    expect(existsSync(stale)).toBe(false);
  });
});

describe('HTTPS range transport (#3411)', () => {
  function fakeGet(status: number, headers: Record<string, string>, body = 'abc') {
    const calls: unknown[][] = [];
    const get = ((...args: unknown[]) => {
      calls.push(args);
      const callback = args[2] as (response: unknown) => void;
      const response = Object.assign(new PassThrough(), {
        statusCode: status,
        headers,
        setTimeout: () => undefined,
      });
      const request = Object.assign(new EventEmitter(), { setTimeout: () => undefined });
      setImmediate(() => {
        callback(response);
        response.end(body);
      });
      return request;
    }) as unknown as typeof httpsGet;
    return Object.assign(get, { calls });
  }

  it('sends a Range request with a User-Agent and accepts the matching 206', async () => {
    const get = fakeGet(206, { 'content-range': 'bytes 0-2/3461420395' });
    const { transport, close } = httpsRangeTransport({}, get);
    const body = await transport('https://x.test/a.whl', 0, 2, new AbortController().signal);
    const chunks: Buffer[] = [];
    for await (const chunk of body) chunks.push(chunk as Buffer);
    expect(Buffer.concat(chunks).toString()).toBe('abc');
    const options = get.calls[0]![1] as { headers: Record<string, string> };
    expect(options.headers).toMatchObject({
      Range: 'bytes=0-2',
      'User-Agent': 'VoiceStudio-setup',
    });
    const sizing = httpsRangeTransport(
      {},
      fakeGet(206, { 'content-range': 'bytes 0-0/3461420395' }),
    );
    expect(await sizing.probeSize('https://x.test/a.whl', new AbortController().signal)).toBe(
      3461420395,
    );
    close();
    sizing.close();
  });

  it('refuses a server that ignores the range, and plain HTTP', async () => {
    const whole = httpsRangeTransport({}, fakeGet(200, {}));
    await expect(
      whole.transport('https://x.test/a.whl', 0, 2, new AbortController().signal),
    ).rejects.toBeInstanceOf(RangeUnsupportedError);
    await expect(
      whole.transport('http://x.test/a.whl', 0, 2, new AbortController().signal),
    ).rejects.toThrow('HTTPS');
    whole.close();
  });
});
