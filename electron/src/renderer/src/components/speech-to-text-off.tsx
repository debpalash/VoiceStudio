import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { engineFamilyState, useEngines } from '@/hooks/use-engines';
import { describeError } from '@/lib/api/client';
import { setSpeechToText } from '@/lib/speech-to-text';

/** True only once the backend says so: an older one never reports the switch. */
export function useSpeechToTextOff() {
  return engineFamilyState(useEngines().data, 'asr')?.enabled === false;
}

/** Turns speech to text back on, then lets the caller carry on. */
export function EnableSpeechToTextButton({ onEnabled }: { onEnabled?: () => void }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const enable = async () => {
    setBusy(true);
    try {
      await setSpeechToText(true, client);
      onEnabled?.();
    } catch (error) {
      toast.error(describeError(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Button
      type="button"
      size="sm"
      className="h-auto max-w-full whitespace-normal"
      disabled={busy}
      onClick={() => void enable()}
    >
      {t('modelSettings.asr_enabled')}
    </Button>
  );
}

/** Shown where a speech-to-text model would be offered while it is turned off. */
export function SpeechToTextOff({ onEnabled }: { onEnabled?: () => void }) {
  const { t } = useTranslation();
  return (
    <div role="status" className="flex flex-wrap items-center gap-3 text-sm">
      <span>{t('asr_missing.off')}</span>
      <EnableSpeechToTextButton onEnabled={onEnabled} />
    </div>
  );
}
