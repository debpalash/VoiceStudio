import { AudioUploadDestination } from '@/components/audio-upload-destination';
import { MicIcon, SquareIcon } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { describeError } from '@/lib/api/client';
import { monitorVoice } from './mic-preview';

export function MicPreviewButton({
  profile,
  onActive,
}: {
  profile: string;
  onActive: (value: boolean) => void;
}) {
  const { t } = useTranslation();
  const [error, setError] = useState('');
  const [active, setActive] = useState(false);
  const current = useRef<AbortController | null>(null);
  useEffect(() => {
    const stop = () => current.current?.abort();
    const hide = () => {
      if (document.hidden) stop();
    };
    document.addEventListener('visibilitychange', hide);
    window.addEventListener('pagehide', stop);
    return () => {
      document.removeEventListener('visibilitychange', hide);
      window.removeEventListener('pagehide', stop);
      stop();
    };
  }, [profile]);
  const toggle = async () => {
    if (current.current) {
      current.current.abort();
      return;
    }
    const controller = new AbortController();
    current.current = controller;
    setError('');
    setActive(true);
    onActive(true);
    const finish = () => {
      if (current.current !== controller) return;
      current.current = null;
      setActive(false);
      onActive(false);
    };
    controller.signal.addEventListener('abort', finish, { once: true });
    try {
      await monitorVoice(profile, controller.signal);
    } catch (err) {
      if (!controller.signal.aborted) setError(describeError(err));
    } finally {
      finish();
    }
  };
  return (
    <div className="flex flex-wrap items-center gap-2 pt-2">
      <Button variant={active ? 'destructive' : 'secondary'} type="button" onClick={toggle}>
        {active ? <SquareIcon /> : <MicIcon />}
        {t(active ? 'clone.stop_recording' : 'segment.preview_title')}
      </Button>
      <span className="text-xs text-muted-foreground">{t('convert.mic_preview_hint')}</span>
      <AudioUploadDestination />
      {error && (
        <span className="text-sm text-destructive" role="alert">
          {error}
        </span>
      )}
    </div>
  );
}
