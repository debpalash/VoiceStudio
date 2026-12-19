import { DownloadIcon } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { SaveAudioButton } from '@/components/save-audio-button';
import { Button, buttonVariants } from '@/components/ui/button';
import { apiFetch, apiPath } from '@/lib/api/client';
import { createObjectUrl, revokeObjectUrl } from '@/lib/audio/object-url';
import { WaveformPlayer, type WaveformPlayerProps } from '@/components/waveform-player';

// Browser media elements cannot attach the share PIN or bearer headers.
export function MusicPlayer({ src, ...props }: WaveformPlayerProps) {
  const { t } = useTranslation();
  const protectedSong = __WEB_DEPLOYMENT__ && src.startsWith('/audio/music-');
  const [loaded, setLoaded] = useState<{ path: string; url: string | null }>();
  useEffect(() => {
    if (!protectedSong) return;
    const controller = new AbortController();
    let url: string | null = null;
    void apiFetch(src, { signal: controller.signal })
      .then((response) => response.blob())
      .then((blob) => {
        if (controller.signal.aborted) return;
        url = createObjectUrl(blob);
        setLoaded({ path: src, url });
      })
      .catch(() => {
        if (!controller.signal.aborted) setLoaded({ path: src, url: null });
      });
    return () => {
      controller.abort();
      revokeObjectUrl(url);
    };
  }, [protectedSong, src]);

  if (!protectedSong) return <WaveformPlayer {...props} src={apiPath(src)} />;
  if (loaded?.path !== src) return <div aria-busy="true" className={props.className} />;
  if (!loaded.url) return <span role="alert">{t('trimmer.audio_load_failed')}</span>;
  return <WaveformPlayer {...props} src={loaded.url} />;
}

export function MusicExport({ id, iconOnly = false }: { id: string; iconOnly?: boolean }) {
  const { t } = useTranslation();
  const [format, setFormat] = useState('wav');
  const [strip, setStrip] = useState(false);
  const label = t('clone.download');
  return (
    <Popover>
      <PopoverTrigger
        className={buttonVariants({ variant: 'ghost', size: iconOnly ? 'icon-sm' : 'sm' })}
        aria-label={label}
        title={label}
      >
        <DownloadIcon />
        {!iconOnly && label}
      </PopoverTrigger>
      <PopoverContent side="top" align="end" className="w-72 space-y-3 p-3">
        <div
          role="group"
          aria-label={t('clone.download_format')}
          className="grid grid-cols-4 gap-1 rounded-lg bg-muted/50 p-1"
        >
          {['wav', 'mp3', 'flac', 'm4a'].map((ext) => (
            <Button
              key={ext}
              size="sm"
              variant={format === ext ? 'secondary' : 'ghost'}
              aria-pressed={format === ext}
              onClick={() => setFormat(ext)}
            >
              {ext.toUpperCase()}
            </Button>
          ))}
        </div>
        <label className="flex cursor-pointer items-start gap-2 px-1 text-sm">
          <input
            type="checkbox"
            className="mt-1 accent-primary"
            checked={strip}
            onChange={(event) => setStrip(event.target.checked)}
          />
          {t('music.strip')}
        </label>
        <div className="flex justify-end border-t pt-2">
          <SaveAudioButton
            url={apiPath(
              '/api/music/tracks/' +
                encodeURIComponent(id) +
                '/export?format=' +
                format +
                '&strip=' +
                strip,
            )}
            suggestedName={'voicestudio-music-' + id + '.' + format}
            label={label + ' · ' + format.toUpperCase()}
          />
        </div>
      </PopoverContent>
    </Popover>
  );
}
