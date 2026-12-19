import { describe, expect, it, vi } from 'vitest';
import {
  applyLocalDevPorts,
  devElectronPids,
  devInstancePorts,
  replacePreviousDevInstance,
  signalProcess,
  stopLeftoverDevApps,
  // @ts-expect-error JavaScript launcher has no separate declaration file.
} from '../../scripts/dev.mjs';

describe('bun dev replaces an earlier dev instance', () => {
  it('uses checkout-local ports for both cleanup and launch without importing other settings', async () => {
    const env = {};
    applyLocalDevPorts(env, () =>
      [
        'OMNIVOICE_UI_PORT="3922"',
        'VOICESTUDIO_ELECTRON_PROXY_PORT=3923 # keep the installed app running',
        'OMNIVOICE_PORT=3924',
        'VOICESTUDIO_ALLOW_MULTIPLE_INSTANCES=1',
        'ELECTRON_EXEC_PATH=other-binary',
      ].join('\n'),
    );
    const clear = vi.fn();
    await replacePreviousDevInstance(env, clear, vi.fn());
    expect(clear).toHaveBeenCalledWith([3923, 3922]);
    expect(env).toEqual({ OMNIVOICE_UI_PORT: '3922', VOICESTUDIO_ELECTRON_PROXY_PORT: '3923' });
  });

  it('keeps shell overrides, including the renderer alias and an ephemeral proxy', () => {
    const env = { VOICESTUDIO_UI_PORT: '4102', VOICESTUDIO_ELECTRON_PROXY_PORT: '0' };
    applyLocalDevPorts(env, () => 'OMNIVOICE_UI_PORT=3922\nVOICESTUDIO_ELECTRON_PROXY_PORT=3923');
    expect(devInstancePorts(env)).toEqual([4102]);
    const canonical = { OMNIVOICE_UI_PORT: '4202' };
    applyLocalDevPorts(canonical, () => 'VOICESTUDIO_UI_PORT=4000');
    expect(devInstancePorts(canonical)).toEqual([3903, 4202]);
  });

  it('uses default ports without a local file and reports unreadable overrides', () => {
    const env = {};
    applyLocalDevPorts(env, () => {
      throw Object.assign(new Error('missing'), { code: 'ENOENT' });
    });
    expect(devInstancePorts(env)).toEqual([3903, 3902]);
    expect(() =>
      applyLocalDevPorts(env, () => {
        throw Object.assign(new Error('unreadable'), { code: 'EACCES' });
      }),
    ).toThrow('unreadable');
  });

  it('clears only the dev proxy and renderer ports, never the backend port', () => {
    expect(devInstancePorts({})).toEqual([3903, 3902]);
    expect(
      devInstancePorts({ VOICESTUDIO_UI_PORT: '4100', VOICESTUDIO_ELECTRON_PROXY_PORT: '4200' }),
    ).toEqual([4200, 4100]);
    // An OS-assigned proxy port has nothing fixed to free.
    expect(devInstancePorts({ VOICESTUDIO_ELECTRON_PROXY_PORT: '0' })).toEqual([3902]);
  });

  it('asks a Windows dev app to close its windows before any forced stop', () => {
    const run = vi.fn();
    signalProcess(42, 'SIGTERM', 'win32', run);
    expect(run).toHaveBeenCalledWith('taskkill', ['/PID', '42'], { encoding: 'utf8' });
  });

  it('stops the old dev app before freeing the ports, unless multiple instances are allowed', async () => {
    const order: string[] = [];
    const clear = vi.fn(async () => void order.push('clear'));
    const stopApps = vi.fn(async () => void order.push('apps'));
    await replacePreviousDevInstance({}, clear, stopApps);
    expect(order).toEqual(['apps', 'clear']);
    await replacePreviousDevInstance(
      { VOICESTUDIO_ALLOW_MULTIPLE_INSTANCES: '1' },
      clear,
      stopApps,
    );
    expect(clear).toHaveBeenCalledTimes(1);
  });

  it('matches only processes running from the dev Electron location', () => {
    const other = process.pid + 1;
    const listing = [
      `  ${other} /repo/electron/node_modules/.cache/voicestudio-electron-dev/x/VoiceStudio.app/Contents/MacOS/Electron .`,
      '  102 /Applications/VoiceStudio.app/Contents/MacOS/VoiceStudio',
      '  103 /repo/electron/node_modules/.cache/voicestudio-electron-dev-old/Electron',
      '  104 /usr/bin/node /repo/electron/node_modules/.cache/voicestudio-electron-dev/x',
    ].join('\n');
    expect(
      devElectronPids(
        listing,
        '/repo/electron/node_modules/.cache/voicestudio-electron-dev/',
        false,
      ),
    ).toEqual([other]);
    expect(
      devElectronPids(
        `${other} C:\\Repo\\electron\\node_modules\\electron\\dist\\electron.exe\r\n5 C:\\Other\\electron.exe`,
        'C:/Repo/electron/node_modules/electron/dist/',
        true,
      ),
    ).toEqual([other]);
  });

  it.each(['darwin', 'linux', 'win32'])(
    'asks a leftover dev app to quit and forces it only if it is still there on %s',
    async (platformName) => {
      const platform = Object.getOwnPropertyDescriptor(process, 'platform')!;
      Object.defineProperty(process, 'platform', { value: platformName, configurable: true });
      try {
        const location = platformName === 'win32' ? 'C:\\dev\\' : '/dev/';
        const executable = location + (platformName === 'win32' ? 'electron.exe' : 'Electron');
        const stubborn = process.pid + 1;
        const graceful = process.pid + 2;
        let running = [stubborn];
        const kill = vi.fn((pid: number, signal: string) => {
          if (signal === 'SIGKILL') running = running.filter((p) => p !== pid);
        });
        await stopLeftoverDevApps({
          location,
          list: () => running.map((pid) => `${pid} ${executable} .`).join('\n'),
          kill,
          sleep: async () => {},
          timeoutMs: 1000,
        });
        expect(kill.mock.calls).toEqual([
          [stubborn, 'SIGTERM'],
          [stubborn, 'SIGKILL'],
        ]);

        kill.mockClear();
        running = [graceful];
        await stopLeftoverDevApps({
          location,
          list: () => running.map((pid) => `${pid} ${executable} .`).join('\n'),
          kill: (pid: number, signal: string) => {
            kill(pid, signal);
            running = [];
          },
          sleep: async () => {},
        });
        expect(kill.mock.calls).toEqual([[graceful, 'SIGTERM']]);
      } finally {
        Object.defineProperty(process, 'platform', platform);
      }
    },
  );
});
