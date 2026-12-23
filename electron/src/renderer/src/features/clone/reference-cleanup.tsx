import { LoaderCircleIcon, WandSparklesIcon } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { CleanupSwitch, RemoveHumSwitch } from '@/components/cleanup-switch';
import { AudioUploadDestination } from '@/components/audio-upload-destination';
import { processAudioFile } from '@/lib/api/audio-tools';
import {
  cleanReference,
  selectReferenceVariant,
  setReferenceRemoveHum,
  useReference,
} from '@/lib/store/reference';

export function ReferenceCleanup() {
  const { t } = useTranslation();
  const { file, variants, pending, removeHum = false } = useReference();
  const controller = useRef<AbortController | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    setFailed(false);
    return () => {
      controller.current?.abort();
      controller.current = null;
    };
  }, [file]);

  const run = async () => {
    const request = new AbortController();
    controller.current = request;
    setFailed(false);
    try {
      await cleanReference(
        (source, dehum) => processAudioFile('cleanup', source, request.signal, dehum),
        request.signal,
      );
    } catch {
      if (!request.signal.aborted) setFailed(true);
    } finally {
      if (controller.current === request) controller.current = null;
    }
  };

  return (
    <div className="space-y-2">
      <RemoveHumSwitch
        checked={removeHum}
        disabled={pending}
        onChange={(value) => {
          setFailed(false);
          setReferenceRemoveHum(value);
        }}
      />
      {variants ? (
        <CleanupSwitch
          cleaned={file === variants.cleaned.file}
          onChange={(cleaned) => selectReferenceVariant(cleaned ? 'cleaned' : 'original')}
        />
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          {pending && controller.current ? (
            <Button
              type="button"
              size="xs"
              variant="ghost"
              onClick={() => controller.current?.abort()}
            >
              <LoaderCircleIcon className="motion-safe:animate-spin" />
              {t('common.cancel')}
            </Button>
          ) : (
            <Button type="button" size="xs" variant="secondary" onClick={run} disabled={pending}>
              <WandSparklesIcon />
              {t('tools.cleanup')}
            </Button>
          )}
          <AudioUploadDestination />
          {failed && (
            <span role="alert" className="text-sm text-destructive">
              {t('tts_errors.audio_io_failed')}
            </span>
          )}
        </div>
      )}
    </div>
  );
}
