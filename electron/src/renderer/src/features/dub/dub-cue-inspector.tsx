import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { VoicesFailed } from '@/components/voices-failed';
import { PlusIcon, XIcon } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Dialog, DialogClose, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { isImeComposing } from '@/lib/ime';
import type { Profile } from '@/lib/api/types';
import { clampSegmentEdit } from '@shared/utils/timeline';
// @ts-expect-error shared JSX component has no declaration file
import VoiceSelector from '@shared/components/VoiceSelector';
import {
  editDubSegment,
  moveResizeDubSegment,
  nextDubSpeakerId,
  setDubSegmentsSpeaker,
  type DubSession,
} from './dub-session';
import { formatSegmentTime, parseSegmentTimeField } from './segment-time-field';
import { segmentTimeLabel } from './segment-time-label';
import { dubCueEditDuration } from './dub-cue-playback';

export function DubCueInspector({
  session,
  index,
  compact,
  speakers,
  sourceVoices,
  profiles,
  disabled,
  onAudition,
  previewLoading,
  onClose,
}: {
  session: DubSession;
  index: number;
  compact: boolean;
  speakers: string[];
  sourceVoices?: string[];
  profiles: Profile[];
  disabled: boolean;
  onAudition?: () => void;
  previewLoading: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [menuLayer, setMenuLayer] = useState<HTMLDivElement | null>(null);
  const segment = session.segments[index];
  const gain = segment.gain ?? 1;
  const fields = (
    <div
      id={compact ? undefined : `dub-segment-options-${index}`}
      className="mt-1.5 space-y-2 rounded-xl border border-border/60 bg-muted/20 p-3"
    >
      <div
        role="group"
        aria-label={t('dub.speaker_label')}
        className="flex flex-wrap items-center gap-1"
      >
        <span className="mr-1 text-muted-foreground">{t('dub.speaker_label')}</span>
        {speakers.map((speaker) => (
          <Button
            key={speaker}
            size="xs"
            variant={segment.speaker_id === speaker ? 'secondary' : 'ghost'}
            aria-pressed={segment.speaker_id === speaker}
            disabled={disabled}
            onClick={() => setDubSegmentsSpeaker(new Set([segment.id]), speaker)}
          >
            {speaker}
          </Button>
        ))}
        <Button
          size="xs"
          variant="ghost"
          disabled={disabled}
          onClick={() =>
            setDubSegmentsSpeaker(new Set([segment.id]), nextDubSpeakerId(session.segments))
          }
        >
          <PlusIcon />
          {t('dub.new_speaker')}
        </Button>
      </div>
      <VoiceSelector
        value={segment.profile_id || ''}
        onChange={(profile_id: string) => editDubSegment(segment.id, { profile_id })}
        profiles={profiles}
        speakerClones={
          session.subtitleOnly ? null : Object.fromEntries((sourceVoices ?? []).map((s) => [s, true]))
        }
        gallery={false}
        presets
        onPreview={onAudition}
        previewLoading={previewLoading}
        disabled={disabled}
        ariaLabel={t('segment.voice')}
        menuPortal={compact ? menuLayer || false : true}
      />
      <VoicesFailed />
      <div className="mt-3 grid grid-cols-2 gap-2">
        <label className="space-y-1">
          <span>{t('player.volume')}</span>
          <Input
            key={`${segment.id}:${gain}`}
            type="number"
            min={0}
            max={2}
            step={0.1}
            defaultValue={gain}
            disabled={disabled}
            onKeyDown={(event) => {
              if (isImeComposing(event)) return;
              if (event.key === 'Enter') event.currentTarget.blur();
              if (event.key === 'Escape') {
                event.currentTarget.value = String(gain);
                event.currentTarget.blur();
              }
            }}
            onBlur={(event) => {
              const field = event.currentTarget;
              const value = field.valueAsNumber;
              if (!(value >= 0 && value <= 2)) {
                if (field.value || field.validity.badInput)
                  toast.error(t('dub.cue_value_range', { min: 0, max: 2 }));
                field.value = String(gain);
              } else if (value !== gain) editDubSegment(segment.id, { gain: value });
            }}
          />
        </label>
        <label className="space-y-1">
          <span>{t('clone.speed')}</span>
          <Input
            key={segment.speed}
            type="number"
            min={0.5}
            max={2}
            step={0.05}
            placeholder={String(session.speed ?? 1)}
            defaultValue={segment.speed ?? ''}
            disabled={disabled}
            onKeyDown={(event) => {
              if (isImeComposing(event)) return;
              if (event.key === 'Enter') event.currentTarget.blur();
              if (event.key === 'Escape') {
                event.currentTarget.value = segment.speed === undefined ? '' : String(segment.speed);
                event.currentTarget.blur();
              }
            }}
            onBlur={(event) => {
              const field = event.currentTarget;
              const speed = field.value === '' ? undefined : field.valueAsNumber;
              if (field.validity.badInput || (speed !== undefined && !(speed >= 0.5 && speed <= 2))) {
                toast.error(t('dub.cue_value_range', { min: 0.5, max: 2 }));
                field.value = segment.speed === undefined ? '' : String(segment.speed);
                return;
              }
              if (speed !== segment.speed) editDubSegment(segment.id, { speed });
            }}
          />
        </label>
        <label className="col-span-2 space-y-1">
          <span>{t('tools.direction')}</span>
          <Input
            value={segment.direction || ''}
            disabled={disabled}
            onChange={(event) =>
              editDubSegment(segment.id, {
                direction: event.target.value,
              })
            }
          />
        </label>
      </div>
      <div className="mt-3 grid grid-cols-2 gap-2">
        {(['start', 'end'] as const).map((edge) => (
          <label key={edge} className="space-y-1">
            <span>{t(edge === 'start' ? 'dubWorkspace.start' : 'dubWorkspace.end')}</span>
            <Input
              key={segment[edge]}
              type="number"
              step="0.01"
              min={edge === 'end' ? segment.start : 0}
              defaultValue={formatSegmentTime(segment[edge])}
              disabled={disabled}
              onKeyDown={(event) => {
                if (isImeComposing(event)) return;
                if (event.key === 'Enter') event.currentTarget.blur();
                if (event.key === 'Escape') {
                  event.currentTarget.value = formatSegmentTime(segment[edge]);
                  event.currentTarget.blur();
                }
              }}
              onBlur={(event) => {
                const value = parseSegmentTimeField(event.currentTarget.value, segment[edge]);
                if (value === null) {
                  event.currentTarget.value = formatSegmentTime(segment[edge]);
                  return;
                }
                const timing = clampSegmentEdit(
                  session.segments,
                  index,
                  edge,
                  { start: segment.start, end: segment.end, [edge]: value },
                  { duration: dubCueEditDuration(session) || undefined },
                );
                event.currentTarget.value = formatSegmentTime(timing[edge]);
                moveResizeDubSegment(segment.id, timing, edge);
              }}
            />
          </label>
        ))}
      </div>
    </div>
  );
  if (!compact) return fields;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        id={`dub-segment-options-${index}`}
        showCloseButton={false}
        finalFocus={() => document.getElementById(`dub-cue-trigger-${index}`)}
        className="inset-x-0 top-auto bottom-0 mx-auto max-h-[80dvh] max-w-2xl translate-x-0 translate-y-0 overflow-visible rounded-b-none p-0 sm:max-w-2xl"
      >
        <div className="max-h-[80dvh] space-y-4 overflow-y-auto p-4">
          <header className="flex items-center justify-between gap-3">
            <DialogTitle>
              {t('batch.seg', {
                current: index + 1,
                total: session.segments.length,
              })}{' '}
              · {segmentTimeLabel(segment.start)}
            </DialogTitle>
            <DialogClose
              render={<Button size="icon-sm" variant="ghost" aria-label={t('common.close')} />}
            >
              <XIcon />
            </DialogClose>
          </header>
          <p dir="auto" className="text-sm">
            {segment.text}
          </p>
          {fields}
        </div>
        <div ref={setMenuLayer} className="pointer-events-none absolute inset-0 z-10" />
      </DialogContent>
    </Dialog>
  );
}
