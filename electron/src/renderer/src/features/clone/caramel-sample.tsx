import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { createObjectUrl, revokeObjectUrl } from '@/lib/audio/object-url';
import { useCloneSetting } from '@/lib/store/clone-settings';
import { CARAMEL_SCRIPT, loadCaramelSample } from '@/lib/store/caramel-sample';
import { CloneDemoAction } from './clone-demo';
import { ConfirmDialog } from './confirm-dialog';
import female from './samples/caramel-2-female.mp3';
import male from './samples/caramel-2-male.mp3';

export function CaramelPreview() {
  const voice = useCloneSetting('presetVoice');
  const src = voice === 'caramel-2-male' ? male : female;
  return <BundledPreview key={src} src={src} />;
}

// The desktop app protocol serves a whole asset for every range request.
// Give the audio element a seekable blob so seeking never repeats part of the demo.
function BundledPreview({ src }: { src: string }) {
  const [url, setUrl] = useState(() => (location.protocol === 'app:' ? '' : src));
  useEffect(() => {
    if (location.protocol !== 'app:') return;
    const controller = new AbortController();
    let objectUrl: string | null = null;
    void fetch(src, { signal: controller.signal })
      .then((response) => response.blob())
      .then((blob) => {
        if (controller.signal.aborted) return;
        objectUrl = createObjectUrl(blob);
        setUrl(objectUrl ?? src);
      })
      .catch(() => {
        if (!controller.signal.aborted) setUrl(src);
      });
    return () => {
      controller.abort();
      revokeObjectUrl(objectUrl);
    };
  }, [src]);
  return url ? <CloneDemoAction compact src={url} /> : null;
}

export function CaramelSample() {
  const { t } = useTranslation();
  const text = useCloneSetting('text');
  const [confirm, setConfirm] = useState(false);
  return (
    <div className="@container flex items-center gap-2 rounded-lg border bg-muted/30 px-3 py-1.5 text-xs">
      <span className="font-medium">Caramel-2</span>
      <CaramelPreview />
      {text !== CARAMEL_SCRIPT && (
        <Button
          className="ms-auto"
          variant="outline"
          size="xs"
          onClick={() => (text.trim() ? setConfirm(true) : loadCaramelSample())}
        >
          {t('audiobook.load_sample')}
        </Button>
      )}
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title={t('audiobook.load_sample')}
        description={t('audiobook.load_sample_confirm')}
        confirmLabel={t('audiobook.load_sample')}
        onConfirm={loadCaramelSample}
      />
    </div>
  );
}
