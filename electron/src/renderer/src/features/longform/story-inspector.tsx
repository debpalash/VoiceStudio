import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { PlayIcon, SquareIcon } from 'lucide-react';
import { isChapterLine } from '@shared/utils/storyExport';
import { castColor, isNarrator } from './cast-color';
import type { Draft } from './longform-session';
import { ChoiceList, IconAction } from './story-chips';
import { VoicePickList } from './voice-pick-list';
import { formatLineTime, formatSpeed, type TimelineClip } from './story-timeline-model';

/** A clip's length in seconds, as the app's language writes it (1.5 s, 1,5 s). */
export function formatClipLength(seconds: number, language: string) {
  return new Intl.NumberFormat(language, {
    style: 'unit',
    unit: 'second',
    unitDisplay: 'narrow',
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  }).format(seconds);
}

type Line = Draft['lines'][number];
type Profile = { id: string; name: string };

function Section({
  title,
  aside,
  children,
}: {
  title: string;
  aside?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="space-y-1.5 border-t border-border/50 pt-3 first:border-t-0 first:pt-0">
      <div className="flex items-center justify-between gap-2 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
        <h3>{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  );
}

/** Track id → { lines, seconds } over the timeline (unassigned lines count as the narrator's). */
export function castBreakdown(clips: TimelineClip[], trackOf: (character?: string) => string) {
  const totals = new Map<string, { lines: number; seconds: number }>();
  for (const clip of clips) {
    const id = trackOf(clip.character);
    const row = totals.get(id) ?? { lines: 0, seconds: 0 };
    row.lines += 1;
    row.seconds += clip.end - clip.start;
    totals.set(id, row);
  }
  return totals;
}

/**
 * The editor's right-hand inspector, as in an editing suite: the selected
 * line's speaker, voice, speed and timing, editable in place. With nothing
 * selected it summarises who speaks how much.
 */
export function StoryInspector({
  draft,
  profiles,
  line,
  clips,
  disabled,
  canPreview,
  previewing,
  trackOf,
  onUpdate,
  onPreview,
  onStopPreview,
}: {
  draft: Draft;
  profiles: Profile[];
  line: Line | null;
  clips: TimelineClip[];
  disabled: boolean;
  canPreview: boolean;
  previewing: boolean;
  trackOf: (character?: string) => string;
  onUpdate: (patch: Partial<Line>) => void;
  onPreview: () => void;
  onStopPreview: () => void;
}) {
  const { t, i18n } = useTranslation();
  if (!line || isChapterLine(line.text)) {
    const totals = castBreakdown(clips, trackOf);
    // Lines with no speaker share the Narrator's track when the cast has one;
    // otherwise they get their own row, as on the timeline.
    const rows = [
      ...draft.cast
        .filter((member) => totals.has(member.id))
        .map((member) => ({
          id: member.id,
          name: member.name,
          color: castColor(draft.cast, member.id),
        })),
      ...(totals.has('')
        ? [{ id: '', name: t('stories.speakerNone'), color: undefined as string | undefined }]
        : []),
    ];
    return (
      <div data-slot="story-inspector" className="space-y-3 text-xs">
        <p className="text-muted-foreground">{t('stories.inspectorEmpty')}</p>
        {rows.length > 0 && (
          <Section title={t('stories.cast')}>
            <ul className="space-y-1">
              {rows.map((member) => {
                const row = totals.get(member.id)!;
                const color = member.color;
                return (
                  <li key={member.id} className="flex items-center gap-2">
                    <span
                      aria-hidden="true"
                      className="size-2 shrink-0 rounded-full bg-muted-foreground/40"
                      style={color ? { backgroundColor: color } : undefined}
                    />
                    <span className="min-w-0 flex-1 truncate">{member.name}</span>
                    <span className="tabular-nums text-muted-foreground">
                      {t('stories.lines', { count: row.lines })}
                    </span>
                    <span className="w-12 text-end font-mono tabular-nums text-muted-foreground">
                      {formatLineTime(row.seconds)}
                    </span>
                  </li>
                );
              })}
            </ul>
          </Section>
        )}
      </div>
    );
  }

  const index = draft.lines.findIndex((l) => l.id === line.id);
  const clip = clips.find((c) => c.id === line.id);
  const character = draft.cast.find((c) => c.id === line.character);
  const narrator = draft.cast.find(isNarrator);
  const color = castColor(draft.cast, character?.id);
  const ownSpeed = typeof line.speed === 'number' && line.speed > 0;
  const speed = ownSpeed ? (line.speed as number) : draft.globalSpeed;
  return (
    <div data-slot="story-inspector" className="space-y-3 text-xs">
      <div className="flex items-center gap-2">
        <span
          aria-hidden="true"
          className="h-4 w-0.5 rounded-full bg-border"
          style={color ? { backgroundColor: color } : undefined}
        />
        <h3 className="min-w-0 flex-1 truncate text-sm font-medium">
          {t('stories.lineOf', { index: index + 1, count: draft.lines.length })}
        </h3>
        <IconAction
          label={t(previewing ? 'common.stop' : 'stories.preview')}
          icon={previewing ? SquareIcon : PlayIcon}
          disabled={!previewing && (disabled || !canPreview)}
          onClick={previewing ? onStopPreview : onPreview}
        />
      </div>
      {clip && (
        <dl className="grid grid-cols-2 gap-2 rounded-md bg-muted/30 px-2 py-1.5 font-mono tabular-nums">
          <div>
            <dt className="font-sans text-[10px] text-muted-foreground">
              {t('stories.lineStart')}
            </dt>
            <dd>{formatLineTime(clip.start)}</dd>
          </div>
          <div>
            <dt className="font-sans text-[10px] text-muted-foreground">
              {t('stories.lineLength')}
            </dt>
            <dd>{formatClipLength(clip.end - clip.start, i18n.language)}</dd>
          </div>
        </dl>
      )}
      <Section title={t('stories.speaker')}>
        <ChoiceList
          label={t('stories.speaker')}
          // Unassigned lines use the book voice, which may differ from a
          // Narrator cast member's, so both stay choosable; with a Narrator in
          // the cast the unassigned choice is named after its voice instead.
          options={[
            { id: '', name: t(narrator ? 'stories.defaultVoice' : 'stories.speakerNone') },
            ...draft.cast,
          ]}
          value={character ? character.id : ''}
          disabled={disabled}
          onSelect={(id) => onUpdate({ character: id || undefined })}
        />
      </Section>
      <Section title={t('stories.lineVoice')}>
        <VoicePickList
          label={t('stories.lineVoice')}
          defaultLabel={t('stories.defaultVoice')}
          profiles={profiles}
          value={line.profileId}
          disabled={disabled}
          onSelect={(profileId) => onUpdate({ profileId })}
        />
      </Section>
      <Section
        title={t('stories.speed')}
        aside={
          <span className="font-mono normal-case tabular-nums text-foreground/90">
            {formatSpeed(speed, i18n.language)}
          </span>
        }
      >
        <input
          className="w-full accent-primary"
          aria-label={t('stories.speed')}
          type="range"
          min="0.5"
          max="2"
          step="0.05"
          value={speed}
          disabled={disabled}
          onChange={(e) => onUpdate({ speed: Number(e.target.value) })}
        />
        {ownSpeed && (
          <button
            type="button"
            className="text-muted-foreground underline-offset-2 hover:text-foreground hover:underline disabled:opacity-50"
            disabled={disabled}
            onClick={() => onUpdate({ speed: null })}
          >
            {t('stories.reset')}
          </button>
        )}
      </Section>
    </div>
  );
}
