import { connect } from 'node:net';
import {
  configuredDownloadUrls,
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
  SOCKS: 'socks4', // Chromium's name for version 4; version 5 is always SOCKS5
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

/** What setup downloads from: its default hosts and any configured mirror, port and all. */
function setupUrls(): string[] {
  return [
    ...DEFAULT_SETUP_HOSTS.map((host) => `https://${host}/`),
    ...configuredDownloadUrls(process.env)
      .filter((url) => /^https?:$/.test(url.protocol))
      .map(String),
  ];
}

let latest: Promise<void> | undefined;

/**
 * Ask again before each setup run: a laptop changes networks. A proxy that does
 * not answer (a closed VPN app leaves its setting behind) is not used, so setup
 * then connects as it did before. Never throws.
 */
export function refreshSystemProxy(
  urls: readonly string[] = setupUrls(),
  answers: (proxy: string) => Promise<boolean> = proxyAnswers,
  timeoutMs = 8_000,
): Promise<void> {
  const mine: Promise<void> = findSystemProxy(urls, answers, timeoutMs).then((found) => {
    // A slower, older lookup must not replace what a newer one found, and its
    // caller must not go on before that newer answer is in place.
    if (mine !== latest) return latest;
    useResolvedProxy(found);
    return undefined;
  });
  latest = mine;
  return mine;
}

/**
 * The proxy the system names for Hugging Face, for the backend to fall back to:
 * Python cannot run PAC scripts. The backend checks it before use. Never throws.
 */
export async function modelDownloadProxy(timeoutMs = 2_500): Promise<string | undefined> {
  const resolve = resolver;
  if (!resolve) return undefined;
  try {
    const answer = await within(resolve('https://huggingface.co/'), timeoutMs);
    return (answer && firstProxyUrl(answer)) || undefined;
  } catch {
    return undefined;
  }
}

async function findSystemProxy(
  urls: readonly string[],
  answers: (proxy: string) => Promise<boolean>,
  timeoutMs: number,
): Promise<{ server: string; bypass: string[] } | undefined> {
  const resolve = resolver;
  if (!resolve) return undefined;
  try {
    const choices = await within(
      Promise.all(urls.map(async (url) => [url, firstProxyUrl(await resolve(url))] as const)),
      timeoutMs,
    );
    const server = choices && mostUsed(choices.map(([, proxy]) => proxy));
    if (!server) return undefined;
    if (!(await answers(server))) {
      console.info('[system-proxy] the system proxy does not answer; connecting without it');
      return undefined;
    }
    // The environment holds one proxy, so the one serving most hosts is used for
    // all that are not direct. NO_PROXY knows only hosts and also excludes their
    // subdomains, so a host with any proxied address or subdomain stays proxied.
    const host = (url: string) => new URL(url).hostname.toLowerCase();
    const proxied = new Set(choices.filter(([, proxy]) => proxy).map(([url]) => host(url)));
    const hosts = [...new Set(urls.map(host))];
    const direct = new Set(hosts.filter((name) => !proxied.has(name)));
    const bypass = [...direct].filter(
      (name) => !hasUncoveredSubdomain(name, hosts, (other) => direct.has(other)),
    );
    return { server, bypass };
  } catch {
    console.info('[system-proxy] the system proxy could not be read');
    return undefined;
  }
}
