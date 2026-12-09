import { describe, expect, it, vi } from 'vitest';
import {
  allowsDisplayAudioCapture,
  allowsRendererPermission,
  installRendererPermissions,
} from './media-permissions';

describe('renderer permissions', () => {
  it('grants trusted audio and denies camera or foreign origins', () => {
    expect(allowsRendererPermission('media', 'app://voicestudio/#/capture', ['audio'])).toBe(
      true,
    );
    expect(allowsRendererPermission('media', 'app://voicestudio/#/capture', ['video'])).toBe(
      false,
    );
    expect(allowsRendererPermission('media', 'https://example.com', ['audio'])).toBe(false);
    expect(
      allowsRendererPermission('media', 'app://voicestudio/frame.html', ['audio'], undefined, false),
    ).toBe(false);
    expect(
      allowsRendererPermission('media', 'http://localhost:3902/#/capture', ['audio'], 'http://localhost:3902'),
    ).toBe(true);
  });

  it('allows only the trusted browser permissions used by the renderer', () => {
    expect(allowsRendererPermission('clipboard-read', 'app://voicestudio/index.html', undefined)).toBe(
      true,
    );
    expect(allowsRendererPermission('fullscreen', 'app://voicestudio/index.html', undefined)).toBe(
      true,
    );
    expect(allowsRendererPermission('notifications', 'app://voicestudio/index.html', undefined)).toBe(
      false,
    );
  });

  it('denies a media request whose type it cannot classify as audio', () => {
    // The app only ever asks for the microphone, so "no type" and "unknown
    // type" are not evidence of an audio-only request: deny them instead of
    // granting whatever Chromium could not name.
    expect(allowsRendererPermission('media', 'app://voicestudio/#/capture', undefined)).toBe(false);
    expect(allowsRendererPermission('media', 'app://voicestudio/#/capture', [])).toBe(false);
    expect(allowsRendererPermission('media', 'app://voicestudio/#/capture', ['unknown'])).toBe(
      false,
    );
    expect(allowsRendererPermission('media', 'app://voicestudio/#/capture', ['audio', 'video'])).toBe(
      false,
    );
    // A named audio request still passes on both handers.
    expect(allowsRendererPermission('media', 'app://voicestudio/#/capture', ['audio'])).toBe(true);
  });

  it('installs matching check and request handlers', () => {
    let check: (...args: any[]) => boolean = () => false;
    let request: (...args: any[]) => void = () => {};
    const fakeSession = {
      setPermissionCheckHandler: vi.fn((handler) => {
        check = handler;
      }),
      setPermissionRequestHandler: vi.fn((handler) => {
        request = handler;
      }),
    };
    installRendererPermissions(fakeSession as never);

    expect(
      check(null, 'media', 'app://voicestudio', {
        isMainFrame: true,
        requestingUrl: 'app://voicestudio/#/capture',
        mediaType: 'audio',
      }),
    ).toBe(true);
    const callback = vi.fn();
    request(
      { getURL: () => 'app://voicestudio/#/capture' },
      'media',
      callback,
      { isMainFrame: true, requestingUrl: 'app://voicestudio/#/capture', mediaTypes: ['video'] },
    );
    expect(callback).toHaveBeenCalledWith(false);
  });

  it('grants loopback display audio only to a trusted main frame requesting audio', () => {
    expect(allowsDisplayAudioCapture('app://voicestudio/#/capture', true)).toBe(true);
    expect(allowsDisplayAudioCapture('app://voicestudio/#/capture', false)).toBe(false);
    expect(allowsDisplayAudioCapture('https://example.com', true)).toBe(false);
    expect(allowsDisplayAudioCapture('app://voicestudio/frame.html', true, undefined, false)).toBe(
      false,
    );
    expect(
      allowsDisplayAudioCapture('http://localhost:3902/#/capture', true, 'http://localhost:3902'),
    ).toBe(true);
  });

  it('installs a display media handler that returns loopback audio for trusted requests', async () => {
    let displayHandler: (...args: any[]) => void = () => {};
    const fakeSession = {
      setPermissionCheckHandler: vi.fn(),
      setPermissionRequestHandler: vi.fn(),
      setDisplayMediaRequestHandler: vi.fn((handler) => {
        displayHandler = handler;
      }),
    };
    const fakeSource = { id: 'screen:0:0', name: 'Entire Screen' };
    const getSources = vi.fn().mockResolvedValue([fakeSource]);
    installRendererPermissions(fakeSession as never, undefined, getSources as never);

    const allowedCallback = vi.fn();
    displayHandler(
      {
        audioRequested: true,
        securityOrigin: 'app://voicestudio',
        frame: { url: 'app://voicestudio/#/clone', parent: null },
      },
      allowedCallback,
    );
    await vi.waitFor(() =>
      expect(allowedCallback).toHaveBeenCalledWith({ video: fakeSource, audio: 'loopback' }),
    );

    const deniedCallback = vi.fn();
    displayHandler(
      {
        audioRequested: true,
        securityOrigin: 'https://evil.example',
        frame: { url: 'https://evil.example/', parent: null },
      },
      deniedCallback,
    );
    expect(deniedCallback).toHaveBeenCalledWith({});
  });
});
