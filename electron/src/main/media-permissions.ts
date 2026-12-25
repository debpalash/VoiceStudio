import type { DesktopCapturerSource, Session } from 'electron';
import { systemAudioGate, type SystemAudioGate } from './system-audio';
import { isTrustedRenderer } from './trusted-renderer';

const TRUSTED_RENDERER_PERMISSIONS = new Set([
  'clipboard-read',
  'clipboard-sanitized-write',
  'fullscreen',
  'speaker-selection',
]);

//: The only media types the app ever asks for. Dictation and recording call
//: getUserMedia with audio constraints only, so a request that names anything
//: else (or names nothing at all) is not one of ours.
const TRUSTED_MEDIA_TYPES = new Set(['audio']);

export function allowsRendererPermission(
  permission: string,
  requestingUrl: string,
  mediaTypes: readonly string[] | undefined,
  devOrigin?: string,
  isMainFrame = true,
  systemAudioArmed = false,
): boolean {
  if (!isMainFrame || !isTrustedRenderer(requestingUrl, devOrigin)) return false;
  // A system-audio recording the user just started (#4707): Chromium asks for
  // display capture, which names no device type. Only an armed request passes;
  // a camera (`video`) request stays denied even then.
  if (systemAudioArmed && (permission === 'media' || permission === 'display-capture')) {
    return !(mediaTypes ?? []).includes('video');
  }
  if (permission !== 'media') return TRUSTED_RENDERER_PERMISSIONS.has(permission);
  // Allow only a non-empty set of known-audio types. Chromium reports
  // `undefined` or `unknown` when it cannot name the request, and treating
  // that as "audio" would grant the camera on exactly the input the check
  // exists to classify.
  return (
    (mediaTypes?.length ?? 0) > 0 && mediaTypes!.every((type) => TRUSTED_MEDIA_TYPES.has(type))
  );
}

/**
 * System-audio capture uses `getDisplayMedia({ video: true, audio: ... })`
 * with loopback audio; the renderer immediately drops the video track. Only
 * the trusted main frame asking for audio may use it, and only once per arm.
 */
export function allowsDisplayAudioCapture(
  requestingUrl: string,
  audioRequested: boolean,
  devOrigin?: string,
  isMainFrame = true,
): boolean {
  return isMainFrame && audioRequested && isTrustedRenderer(requestingUrl, devOrigin);
}

type GetScreenSources = () => Promise<DesktopCapturerSource[]>;

const defaultGetScreenSources: GetScreenSources = async () => {
  const { desktopCapturer } = await import('electron');
  // No thumbnails: the screen source only carries the loopback audio.
  return desktopCapturer.getSources({ types: ['screen'], thumbnailSize: { width: 0, height: 0 } });
};

/**
 * Electron requires both handlers for complete Chromium permission handling.
 * VoiceStudio grants its trusted renderer audio capture and the small set of
 * browser permissions its existing controls use; every foreign origin, camera
 * request, and media request whose type Chromium does not name as audio
 * remains denied, except the one display capture a system-audio recording arms.
 */
export function installRendererPermissions(
  session: Session,
  devOrigin?: string,
  getScreenSources: GetScreenSources = defaultGetScreenSources,
  gate: SystemAudioGate = systemAudioGate,
): void {
  session.setPermissionCheckHandler((webContents, permission, requestingOrigin, details) =>
    allowsRendererPermission(
      permission,
      details.requestingUrl || requestingOrigin || webContents?.getURL() || '',
      details.mediaType ? [details.mediaType] : undefined,
      devOrigin,
      details.isMainFrame,
      gate.isArmed(),
    ),
  );
  session.setPermissionRequestHandler((webContents, permission, callback, details) => {
    const request = details as Electron.MediaAccessPermissionRequest;
    callback(
      allowsRendererPermission(
        permission,
        details.requestingUrl || request.securityOrigin || webContents.getURL(),
        request.mediaTypes,
        devOrigin,
        details.isMainFrame,
        gate.isArmed(),
      ),
    );
  });
  if (typeof session.setDisplayMediaRequestHandler === 'function') {
    session.setDisplayMediaRequestHandler((request, callback) => {
      const requestingUrl = request.frame?.url || request.securityOrigin || '';
      const isMainFrame = !!request.frame && !request.frame.parent;
      if (
        !allowsDisplayAudioCapture(requestingUrl, request.audioRequested, devOrigin, isMainFrame) ||
        !gate.consume()
      ) {
        callback({});
        return;
      }
      void getScreenSources()
        .then((sources) => {
          const source = sources[0];
          if (!source) {
            callback({});
            return;
          }
          callback({ video: source, audio: 'loopback' });
        })
        .catch((err) => {
          console.warn(
            '[media-permissions] failed to resolve screen source for loopback audio',
            err instanceof Error ? err.name : 'unknown error',
          );
          callback({});
        });
    });
  }
}
