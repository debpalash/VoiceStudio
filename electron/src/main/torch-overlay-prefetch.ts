/**
 * Resumable download of the PyTorch overlay wheels (cu126, CPU, Linux ROCm).
 *
 * These are installed by `uv pip install` outside the locked sync, and the
 * pinned uv restarts a dropped 2 GB+ wheel from zero. The wheels uv would
 * download are fetched first with the locked-wheel prefetch, checked against
 * the sha256 on the index page it came from, and given to uv as `file://`
 * requirements. Where PyTorch's server is blocked or crawling, the same files
 * come from its regional mirror, checked against hashes shipped with the app.
 *
 * Only an optimisation: anything unexpected ends in the ordinary install.
 */

import { readFile, stat, statfs } from 'node:fs/promises';
import { join } from 'node:path';
import { downloadRuntimeInstaller } from './runtime-download';
import type { RuntimeRunner } from './runtime-project';
import {
  clearPrefetchedWheels,
  httpsRangeTransport,
  parseDryRun,
  prefetchConnections,
  prefetchWheels,
  wheelMatchesHost,
  type LockedWheel,
  type WheelHost,
} from './wheel-prefetch';

const DIR_NAME = 'torch-overlay-wheels';
const INDEX_TIMEOUT_MS = 60_000;
/** Room uv needs to unpack a PyTorch wheel while the downloaded copy exists. */
const UNPACK_RESERVE_BYTES = 8 * 1024 ** 3;

/** Beside the runtime so a Retry resumes it; `.tmp` is already a runtime entry. */
export function torchOverlayDir(project: string): string {
  return join(project, '..', '.tmp', DIR_NAME);
}

/** The one wheel of `name==version` for this host on a PEP 503 index page, with its sha256. */
export function indexWheel(
  page: string,
  pageUrl: string,
  name: string,
  version: string,
  host: WheelHost,
): LockedWheel | null {
  const found: LockedWheel[] = [];
  for (const match of page.matchAll(/href="([^"#]+)#sha256=([0-9a-f]{64})"/g)) {
    let url: string;
    let filename: string;
    try {
      const parsed = new URL(match[1]!, pageUrl);
      url = parsed.href;
      filename = decodeURIComponent(parsed.pathname.split('/').at(-1) ?? '');
    } catch {
      continue;
    }
    if (
      filename.startsWith(`${name}-${version}-`) &&
      filename.endsWith('.whl') &&
      !/[\\/]/.test(filename) &&
      wheelMatchesHost(filename, host)
    )
      found.push({ name, version, url, filename, sha256: match[2]!, size: 0 });
  }
  return found.length === 1 ? found[0]! : null;
}

const REINSTALL = '--reinstall-package';

export interface TorchOverlayOptions {
  uv: string;
  project: string;
  /** The real runtime folder (Store apps are redirected), which uv can read. */
  wheelRoot: string;
  python: string;
  /** `uv pip install` arguments after `--python <python>`. */
  args: readonly string[];
  /** Packages being repaired: their `--reinstall-package` is always honoured. */
  repair: readonly string[];
  env: NodeJS.ProcessEnv;
  run: RuntimeRunner;
  signal: AbortSignal;
  log?: (line: string) => void;
  transfer?: (name: string, received: number, total: number, host?: string) => void;
  /** PyTorch mirror to use first, or to move to when PyTorch's server fails. */
  torchMirror?: string | null;
  torchFallbackMirror?: string | null;
  /** `name==version` to its wheel here, with a hash that needs no index page. */
  known?: ReadonlyMap<string, LockedWheel>;
  /** The locked sync before this step installed everything these wheels depend on. */
  depsLocked?: boolean;
}

/** `uv pip install` the overlay, from resumable downloads where that is possible. */
export async function installTorchOverlay(options: TorchOverlayOptions): Promise<void> {
  const { uv, project, python, env, run, signal, log = () => {}, transfer } = options;
  let args = [...options.args];
  const install = (values: readonly string[]) =>
    run(uv, ['pip', 'install', '--python', python, ...values], project, env);
  const dir = torchOverlayDir(options.wheelRoot);
  // A kept partial download must not be what fills the disk under uv.
  const releaseIfTight = async () => {
    const info = await statfs(dir).catch(() => null);
    if (info && info.bavail * info.bsize < UNPACK_RESERVE_BYTES) await clearPrefetchedWheels(dir);
  };
  const local = new Map<string, string>();
  const mirrorable = Boolean(options.torchMirror || options.torchFallbackMirror);
  /** Every PyTorch package is installed already or downloaded here. */
  let complete = () => false;
  // PyTorch's server did not answer or crawls: do not wait for it at all.
  let direct = false;
  try {
    const connections = prefetchConnections();
    const index = args[args.indexOf('--extra-index-url') + 1];
    // Only exact local-version pins (`torch==2.10.0+cpu`) name one known build.
    const pins = args.flatMap((arg) => {
      const match = /^([a-z]+)==([^+]+\+.+)$/.exec(arg);
      return match ? [{ arg, name: match[1]!, version: match[2]! }] : [];
    });
    if (connections >= 2 && !env.UV_OFFLINE && !process.env.UV_OFFLINE && index && pins.length) {
      const minor = /^version(?:_info)?\s*=\s*3\.(\d+)/m.exec(
        await readFile(join(project, '.venv', 'pyvenv.cfg'), 'utf8'),
      )?.[1];
      if (!minor) throw new Error('unknown Python version');
      const host = { platform: process.platform, arch: process.arch, pythonMinor: Number(minor) };
      // A wheel installed from here has no copy in uv's cache under the index,
      // so a routine reinstall would download it again: it is already in place.
      const site = join(
        project,
        '.venv',
        ...(process.platform === 'win32' ? ['Lib'] : ['lib', `python3.${minor}`]),
        'site-packages',
      );
      for (const { name, version } of pins) {
        const origin = await readFile(
          join(site, `${name}-${version}.dist-info`, 'direct_url.json'),
          'utf8',
        ).catch(() => '');
        // Repairs keep the flag: they first evict the package from uv's cache.
        if (origin.includes(`/${DIR_NAME}/`) && !options.repair.includes(name)) {
          const at = args.findIndex((a, i) => a === name && args[i - 1] === '--reinstall-package');
          if (at > 0) args.splice(at - 1, 2);
        }
      }
      const knownWheel = (name: string, version: string) => {
        const wheel = mirrorable ? options.known?.get(`${name}==${version}`) : undefined;
        return wheel && wheelMatchesHost(wheel.filename, host) ? wheel : undefined;
      };
      const everyKnown = pins.every(({ name, version }) => knownWheel(name, version));
      direct = Boolean(options.torchMirror) && everyKnown;
      const missing = async () => {
        const names = await Promise.all(
          pins.map(async ({ name, version }) =>
            options.repair.includes(name) ||
            !(await stat(join(site, `${name}-${version}.dist-info`)).catch(() => null))
              ? `${name}==${version}`
              : null,
          ),
        );
        return new Set(names.filter((pin) => pin !== null));
      };
      // Without the reinstall flags, the dry run lists only what is neither
      // installed nor cached, i.e. what uv would really download.
      const plain = args.filter(
        (arg, i) => arg !== '--reinstall-package' && args[i - 1] !== '--reinstall-package',
      );
      const dryRun = async () => {
        const output = await run(
          uv,
          ['-v', 'pip', 'install', '--python', python, ...plain, '--dry-run'],
          project,
          env,
          { timeoutMs: 300_000, quiet: true },
        );
        return new Set(
          parseDryRun(String(output ?? '')).uncached.map(
            ({ name, version }) => `${name}==${version}`,
          ),
        );
      };
      const uncached = direct
        ? await missing()
        : await dryRun().catch((error: unknown) => {
            // uv cannot read a blocked index, but the mirrored files need none.
            signal.throwIfAborted();
            if (!everyKnown) throw error;
            return missing();
          });
      const absent = await missing();
      complete = () =>
        pins.every(
          ({ arg, name }) =>
            local.has(arg) ||
            (!absent.has(arg) &&
              !args.some((a, i) => a === name && args[i - 1] === '--reinstall-package')),
        );
      const wheels: LockedWheel[] = [];
      for (const { name, version } of pins) {
        if (!uncached.has(`${name}==${version}`)) continue;
        const known = knownWheel(name, version);
        if (known) {
          wheels.push(known);
          continue;
        }
        const pageUrl = `${index.replace(/\/+$/, '')}/${name}/`;
        const page = await downloadRuntimeInstaller(
          pageUrl,
          env,
          AbortSignal.any([signal, AbortSignal.timeout(INDEX_TIMEOUT_MS)]),
        ).catch((error: Error) => {
          throw new Error(`index page on ${new URL(pageUrl).host}: ${error.message}`);
        });
        const wheel = indexWheel(page, pageUrl, name, version, host);
        if (wheel) wheels.push(wheel);
        else log(`No hashed ${name} wheel on ${new URL(pageUrl).host}; uv will download it.`);
      }
      if (wheels.length) {
        const { transport, probeSize, close } = httpsRangeTransport(env);
        try {
          const files = await prefetchWheels(wheels, {
            dir,
            connections,
            transport,
            probeSize,
            signal,
            reserveBytes: UNPACK_RESERVE_BYTES,
            log,
            transfer,
            torchMirror: options.torchMirror,
            torchFallbackMirror: options.torchFallbackMirror,
            // The small wheels too: uv has no other way to a blocked server's files.
            minBytes: mirrorable ? 1 : undefined,
          });
          for (const wheel of wheels) {
            const file = files.get(wheel.url);
            if (file) local.set(`${wheel.name}==${wheel.version}`, file);
          }
        } finally {
          close();
        }
      }
    }
  } catch (error) {
    signal.throwIfAborted();
    log(
      `Resumable PyTorch download unavailable (${String((error as Error)?.message ?? error)
        .split('\n')[0]!
        .slice(0, 200)}); uv will download it.`,
    );
  }
  signal.throwIfAborted();
  if (local.size || (direct && complete())) {
    const files = args.map((arg) => local.get(arg) ?? arg);
    // With every PyTorch wheel here only their dependencies are missing, and
    // those are on PyPI: PyTorch's index, which may be blocked, is not needed.
    const at = files.indexOf('--extra-index-url');
    const withoutIndex =
      !mirrorable || !complete() || at < 0
        ? null
        : options.depsLocked
          ? // Nothing is left to look up, so no index gets a say in what is installed.
            [
              '--no-index',
              '--no-deps',
              ...[...local].flatMap(([pin, file]) => {
                const name = pin.split('==')[0]!;
                const flag = args.findIndex((a, i) => a === name && args[i - 1] === REINSTALL);
                return flag > 0 ? [REINSTALL, name, file] : [file];
              }),
            ]
          : [...files.slice(0, at), ...files.slice(at + 2)];
    if (withoutIndex && !local.size && options.depsLocked) return; // all of it is installed
    try {
      if (direct && withoutIndex) await install(withoutIndex);
      else
        await install(files).catch(async (error: unknown) => {
          signal.throwIfAborted();
          if (!withoutIndex) throw error;
          await install(withoutIndex);
        });
      await clearPrefetchedWheels(dir);
      return;
    } catch (error) {
      signal.throwIfAborted();
      log(
        `Install from the pre-downloaded PyTorch wheels failed (${String(
          (error as Error)?.message ?? error,
        )
          .split('\n')[0]!
          .slice(0, 200)}); letting uv download them.`,
      );
    }
  }
  await releaseIfTight();
  await install(args);
  await clearPrefetchedWheels(dir);
}
