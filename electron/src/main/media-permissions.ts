import type { Session } from 'electron';
import { isTrustedRenderer } from './trusted-renderer';

const TRUSTED_RENDERER_PERMISSIONS = new Set([
  'clipboard-read',
  'clipboard-sanitized-write',
  'fullscreen',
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
): boolean {
  if (!isMainFrame || !isTrustedRenderer(requestingUrl, devOrigin)) return false;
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
 * Electron requires both handlers for complete Chromium permission handling.
 * VoiceStudio grants its trusted renderer audio capture and the small set of
 * browser permissions its existing controls use; every foreign origin, camera
 * request, and media request whose type Chromium does not name as audio
 * remains denied.
 */
export function installRendererPermissions(session: Session, devOrigin?: string): void {
  session.setPermissionCheckHandler(
    (webContents, permission, requestingOrigin, details) =>
      allowsRendererPermission(
        permission,
        details.requestingUrl || requestingOrigin || webContents?.getURL() || '',
        details.mediaType ? [details.mediaType] : undefined,
        devOrigin,
        details.isMainFrame,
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
      ),
    );
  });
}
