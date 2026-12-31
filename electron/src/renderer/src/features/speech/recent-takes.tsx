import { useEffect, useRef } from 'react';
import { speechDraft } from './speech-draft';
import { CornerUpLeftIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { AudioPreviewButton } from '@/components/audio-preview-button';
import { SaveAudioButton } from '@/components/save-audio-button';
import { Button } from '@/components/ui/button';
import { displayTitle, formatRelative, formatSeconds } from '@/features/clone/format';
import { audioMp3Url, audioUrl, describeError } from '@/lib/api/client';
import { fullTake } from '@/lib/api/history';
import type { HistoryItem } from '@/lib/api/types';
import { useGalleryTakes } from './gallery-takes';
import { VoiceAvatar } from './voice-identity';

const SHOWN = 20;

/** Earlier results with gallery voices: compare, save, or bring a script back. */
export function RecentTakes({ onReuse }: { onReuse: (text: string) => void }) {
  const { t, i18n } = useTranslation();
  const takes = useGalleryTakes().slice(0, SHOWN);
  const revision = useRef(0);
  useEffect(() => {
    // Typing, undo, a new selection or leaving the page invalidates a pending fetch.
    const invalidate = () => {
      revision.current++;
    };
    const subscription = speechDraft.subscribe(invalidate);
    return () => {
      invalidate();
      subscription.unsubscribe();
    };
  }, []);
  if (!takes.length) return null;
  const reuse = async (item: HistoryItem) => {
    const request = ++revision.current;
    try {
      const take = await fullTake(item);
      if (request === revision.current) onReuse(take.text);
    } catch (cause) {
      if (request === revision.current) toast.error(describeError(cause));
    }
  };
  return (
    <section aria-label={t('clone.history_title')} className="shrink-0">
      <h2 className="px-1 pb-1.5 text-sm font-medium text-muted-foreground">
        {t('clone.history_title')}
      </h2>
      <ul className="studio-scrollbar max-h-48 overflow-y-auto rounded-2xl border border-border/60 bg-card/45 p-1">
        {takes.map(({ item, voiceId, voiceName, gender }) => (
          <li
            key={item.id}
            className="flex items-center gap-3 rounded-xl px-2.5 py-2 hover:bg-accent/40"
          >
            <VoiceAvatar id={voiceId} gender={gender} />
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm" title={displayTitle(item.text).slice(0, 300)}>
                {displayTitle(item.text)}
              </p>
              <p className="truncate text-xs text-muted-foreground tabular-nums">
                {[
                  voiceName,
                  item.duration_seconds == null ? '' : `${formatSeconds(item.duration_seconds)}s`,
                  formatRelative(item.created_at, i18n.language),
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-0.5">
              <AudioPreviewButton
                src={audioUrl(item.audio_path)}
                source={'speech-take-' + item.id}
              />
              <Button
                variant="ghost"
                size="icon-sm"
                title={t('clone.history_reuse')}
                aria-label={t('clone.history_reuse')}
                onClick={() => void reuse(item)}
              >
                <CornerUpLeftIcon />
              </Button>
              <SaveAudioButton
                iconOnly
                url={audioUrl(item.audio_path)}
                mp3Url={audioMp3Url(item.audio_path)}
                suggestedName={`voicestudio-${item.id}.wav`}
              />
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
