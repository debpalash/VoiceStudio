import { connect } from 'node:net';
import {
  configuredDownloadHosts,
  DEFAULT_SETUP_HOSTS,
  hasUncoveredSubdomain,
  useResolvedProxy,
} from './proxy-env';

/**
 * The proxy this computer uses, as Chromium resolves it: macOS and Linux system
 * settings, and automatic (PAC) scripts on every platform. Setup's downloads
 * take their proxy from the environment, so the answer is passed on there.
 */
type ResolveProxy = (url: string) => Promise<string>;

let resolver: ResolveProxy | undefined;

/** Set once Electron is ready; without it setup keeps to environment variables. */
export function setProxyResolver(resolve: ResolveProxy | undefined): void {
  resolver = resolve;
}

const SCHEMES: Record<string, string> = {
  PROXY: 'http',
  HTTPS: 'https',
  SOCKS: 'socks5h',
  SOCKS5: 'socks5h',
  SOCKS4: 'socks4',
};

/** The first choice of a PAC answer ("PROXY a:80; DIRECT") as a URL; null means direct. */
export function firstProxyUrl(answer: string): string | null {
  const [kind, address] = (answer.split(';')[0] ?? '').trim().split(/\s+/);
  const scheme = SCHEMES[kind?.toUpperCase() ?? ''];
  if (!scheme || !address) return null;
  try {
    const url = new URL(`${scheme}://${address}`);
    return url.hostname && !url.username ? `${scheme}://${address}` : null;
  } catch {
    return null;
  }
}

const DEFAULT_PORTS: Record<string, number> = { 'http:': 80, 'https:': 443 };

/** Whether something accepts connections there. */
export function proxyAnswers(proxy: string, timeoutMs = 2_500): Promise<boolean> {
  const url = new URL(proxy);
  return new Promise((resolve) => {
    const socket = connect({
      host: url.hostname.replace(/^\[|\]$/g, ''),
      port: Number(url.port) || (DEFAULT_PORTS[url.protocol] ?? 1080),
    });
    const settle = (answered: boolean) => {
      socket.destroy();
      resolve(answered);
    };
    socket.setTimeout(timeoutMs, () => settle(false));
    socket.once('connect', () => settle(true));
    socket.once('error', () => settle(false));
  });
}

/** Bounds a PAC script that never answers. */
function within<T>(work: Promise<T>, timeoutMs: number): Promise<T | undefined> {
  let timer: NodeJS.Timeout | undefined;
  return Promise.race([
    work,
    new Promise<undefined>((resolve) => {
      timer = setTimeout(() => resolve(undefined), timeoutMs);
    }),
  ]).finally(() => clearTimeout(timer));
}

/** The proxy most hosts use; the first one on a tie. */
function mostUsed(proxies: readonly (string | null)[]): string | undefined {
  const counts = new Map<string, number>();
  for (const proxy of proxies) if (proxy) counts.set(proxy, (counts.get(proxy) ?? 0) + 1);
  return [...counts].sort((a, b) => b[1] - a[1])[0]?.[0];
}

/**
 * Ask again before each setup run: a laptop changes networks. A proxy that does
 * not answer (a closed VPN app leaves its setting behind) is not used, so setup
 * then connects as it did before. Never throws.
 */
export async function refreshSystemProxy(
  // Mirrors the user configured count too: an internal one is often direct.
  hosts: readonly string[] = [
    ...new Set([...DEFAULT_SETUP_HOSTS, ...configuredDownloadHosts(process.env)]),
  ],
  answers: (proxy: string) => Promise<boolean> = proxyAnswers,
  timeoutMs = 8_000,
): Promise<void> {
  useResolvedProxy(undefined);
  const resolve = resolver;
  if (!resolve) return;
  try {
    const choices = await within(
      Promise.all(
        hosts.map(
          async (host) => [host, firstProxyUrl(await resolve(`https://${host}/`))] as const,
        ),
      ),
      timeoutMs,
    );
    const server = choices && mostUsed(choices.map(([, proxy]) => proxy));
    if (!server) return;
    if (!(await answers(server))) {
      console.info('[system-proxy] the system proxy does not answer; connecting without it');
      return;
    }
    // The environment holds one proxy, so the one serving most hosts is used for
    // all that are not direct. NO_PROXY also excludes subdomains, so a host with a
    // proxied subdomain stays proxied.
    const direct = new Set(choices.filter(([, proxy]) => !proxy).map(([host]) => host));
    const bypass = [...direct].filter(
      (host) => !hasUncoveredSubdomain(host, hosts, (other) => direct.has(other)),
    );
    useResolvedProxy({ server, bypass });
  } catch {
    console.info('[system-proxy] the system proxy could not be read');
  }
}
