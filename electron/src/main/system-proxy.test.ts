// @vitest-environment node
import { createServer, type AddressInfo } from 'node:net';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { downloadProxyEnv, useResolvedProxy } from './proxy-env';
import { setupProxyForUrl } from './runtime-download';
import { firstProxyUrl, proxyAnswers, refreshSystemProxy, setProxyResolver } from './system-proxy';

const HOSTS = ['pypi.org', 'files.pythonhosted.org', 'astral.sh', 'mirror.company.test'];
const yes = async () => true;

afterEach(() => {
  setProxyResolver(undefined);
  useResolvedProxy(undefined);
});

describe('the proxy this computer uses', () => {
  it('reads the first choice of an automatic proxy script', () => {
    expect(firstProxyUrl('PROXY proxy.company.test:8080; DIRECT')).toBe(
      'http://proxy.company.test:8080',
    );
    expect(firstProxyUrl('SOCKS5 127.0.0.1:1080')).toBe('socks5h://127.0.0.1:1080');
    expect(firstProxyUrl('HTTPS secure.test:443')).toBe('https://secure.test:443');
    expect(firstProxyUrl('DIRECT; PROXY late.test:80')).toBeNull();
    expect(firstProxyUrl('')).toBeNull();
    expect(firstProxyUrl('PROXY')).toBeNull();
  });

  it.each(['darwin', 'linux', 'win32'] as const)(
    'reaches setup downloads on %s',
    async (platform) => {
      setProxyResolver(async (url) =>
        url.includes('company') ? 'DIRECT' : 'PROXY proxy.company.test:8080',
      );
      await refreshSystemProxy(HOSTS, yes);
      const env = downloadProxyEnv({}, platform, () => undefined);
      expect(setupProxyForUrl('https://files.pythonhosted.org/x.whl', env)).toBe(
        'http://proxy.company.test:8080',
      );
      expect(setupProxyForUrl('https://mirror.company.test/x.whl', env)).toBe('');
      expect(env.NO_PROXY).toContain('127.0.0.1');
    },
  );

  it('leaves an explicit choice alone', async () => {
    setProxyResolver(async () => 'PROXY system.test:80');
    await refreshSystemProxy(HOSTS, yes);
    expect(downloadProxyEnv({ HTTPS_PROXY: 'http://mine:1' }, 'linux').HTTPS_PROXY).toBe(
      'http://mine:1',
    );
    expect(downloadProxyEnv({ ALL_PROXY: 'http://mine:1' }, 'linux').HTTPS_PROXY).toBeUndefined();
    expect(downloadProxyEnv({}, 'win32', () => 'registry.test:80').HTTPS_PROXY).toBe(
      'http://registry.test:80',
    );
  });

  it('connects directly when the proxy does not answer, cannot be read or is gone', async () => {
    const none = () => downloadProxyEnv({}, 'darwin').HTTPS_PROXY;
    setProxyResolver(async () => 'PROXY system.test:80');
    await refreshSystemProxy(HOSTS, yes);
    expect(none()).toBe('http://system.test:80');
    await refreshSystemProxy(HOSTS, async () => false);
    expect(none()).toBeUndefined();
    setProxyResolver(async () => Promise.reject(new Error('broken script')));
    await refreshSystemProxy(HOSTS, yes);
    expect(none()).toBeUndefined();
    setProxyResolver(() => new Promise(() => undefined));
    await refreshSystemProxy(HOSTS, yes, 20);
    expect(none()).toBeUndefined();
  });

  it('keeps a configured internal mirror direct', async () => {
    vi.stubEnv('UV_PYTHON_INSTALL_MIRROR', 'https://python.intranet.test/builds');
    try {
      setProxyResolver(async (url) => (url.includes('intranet') ? 'DIRECT' : 'PROXY p.test:80'));
      await refreshSystemProxy(undefined, yes);
      const env = downloadProxyEnv({}, 'linux');
      expect(setupProxyForUrl('https://python.intranet.test/builds/x', env)).toBe('');
      expect(setupProxyForUrl('https://pypi.org/simple/', env)).toBe('http://p.test:80');
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it('uses the proxy that serves most hosts when a script names several', async () => {
    setProxyResolver(async (url) =>
      url.includes('pypi.org') ? 'PROXY one.test:80' : 'PROXY two.test:80',
    );
    await refreshSystemProxy(HOSTS, yes);
    expect(downloadProxyEnv({}, 'linux').HTTPS_PROXY).toBe('http://two.test:80');
  });

  it('keeps a direct host proxied when that would also bypass a proxied subdomain', async () => {
    setProxyResolver(async (url) =>
      url === 'https://company.test/' ? 'DIRECT' : 'PROXY p.test:80',
    );
    await refreshSystemProxy(['company.test', 'files.company.test'], yes);
    const env = downloadProxyEnv({}, 'darwin');
    expect(setupProxyForUrl('https://files.company.test/x', env)).toBe('http://p.test:80');
  });

  it('notices whether a proxy accepts connections', async () => {
    const server = createServer((socket) => socket.end()).listen(0, '127.0.0.1');
    await vi.waitFor(() => expect(server.listening).toBe(true));
    const { port } = server.address() as AddressInfo;
    expect(await proxyAnswers(`http://127.0.0.1:${port}`)).toBe(true);
    await new Promise((resolve) => server.close(resolve));
    expect(await proxyAnswers(`http://127.0.0.1:${port}`)).toBe(false);
  });
});
