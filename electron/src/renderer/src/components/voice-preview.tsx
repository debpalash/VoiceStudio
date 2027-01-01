import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { AudioPreviewButton } from '@/components/audio-preview-button';
import { modelLicenceRequirements } from '@/features/settings/model-license-contract';
import { useResolvedLicenceError } from '@/hooks/use-resolved-licence-error';
import { ApiError, apiFetch, apiPath, describeError } from '@/lib/api/client';

/** Where the backend serves a gallery voice's preview clip. */
export const galleryPreviewPath = (id: string) =>
  '/archetypes/' + encodeURIComponent(id) + '/preview';

/**
 * A voice's preview that says why it can't play. An <audio> element
 * hides the server's reason, so the first click also asks for the clip through
 * the API client, which opens the licence dialog when the model needs it. The
 * backend renders a clip once however many requests wait for it.
 */
export function VoicePreview({
  path,
  fallbackPath,
  source,
  onInteract,
  onPlaying,
  onReady,
}: {
  path: string;
  fallbackPath?: string;
  source: string;
  onInteract: () => void;
  onPlaying: () => void;
  onReady?: () => void;
}) {
  const probe = useRef<AbortController | null>(null);
  const played = useRef(false);
  const [error, setError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);
  const stopProbe = () => {
    probe.current?.abort();
    probe.current = null;
  };
  useEffect(() => stopProbe, []);
  // Accepted: back from the error icon to a fresh play button.
  const resolved = useCallback(() => {
    setError(null);
    setAttempt((value) => value + 1);
  }, []);
  useResolvedLicenceError(error, resolved);

  const explainFailure = async (url: string) => {
    // A second click while loading cancels the preview, and this with it.
    if (probe.current) return stopProbe();
    if (played.current) return;
    const active = new AbortController();
    probe.current = active;
    setError(null);
    try {
      const response = await apiFetch(url, { signal: active.signal });
      await response.body?.cancel();
    } catch (cause) {
      if (active.signal.aborted) return;
      setError(cause);
      const licence = cause instanceof ApiError && modelLicenceRequirements(cause.payload);
      if (!licence) toast.error(describeError(cause));
    } finally {
      if (probe.current === active) probe.current = null;
    }
  };

  return (
    <AudioPreviewButton
      key={attempt}
      onInteract={(usingFallback) => {
        onInteract();
        void explainFailure((usingFallback && fallbackPath) || path);
      }}
      onFallback={() => {
        if (!fallbackPath) return;
        stopProbe();
        void explainFailure(fallbackPath);
      }}
      onPlaying={() => {
        played.current = true;
        stopProbe();
        onPlaying();
      }}
      src={apiPath(path)}
      fallbackSrc={fallbackPath && apiPath(fallbackPath)}
      source={source}
      onReady={onReady}
    />
  );
}
