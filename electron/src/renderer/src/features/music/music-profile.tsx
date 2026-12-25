import { useTranslation } from 'react-i18next';
import { AudioLinesIcon, ChevronDownIcon, Disc3Icon, Mic2Icon } from 'lucide-react';
import { Input } from '@/components/ui/input';
import type { HistoryItem } from '@/lib/api/types';
import { presets } from './music-presets';

export const musicFields = {
  genre: 'audiobook.meta_genre',
  mood: 'music.mood',
  instruments: 'music.instruments',
  bpm: 'BPM',
  key: 'music.key',
  language: 'clone.language',
};
export const singerFields = {
  personality: 'music.personality',
  age: 'clone.cat_Age',
  'vocal range': 'music.range',
  'voice style': 'clone.style',
  gender: 'clone.cat_Gender',
  accent: 'clone.cat_AccentDialect',
};
const creditFields = {
  title: 'audiobook.meta_title',
  artist: 'music.artist',
  album: 'music.album',
  year: 'audiobook.meta_year',
  playlist: 'music.playlist',
};
export type Direction = Partial<
  Record<keyof typeof musicFields | keyof typeof singerFields, string>
>;
export type Credits = Partial<Record<keyof typeof creditFields, string>> & { cover?: number };
export type Recipe = {
  lyrics?: string;
  score?: boolean;
  abc_score?: string;
  duration?: number;
  direction?: Direction;
  credits?: Credits;
  parent?: string | null;
};
export type Track = HistoryItem & { music?: Recipe };
export function trackTitle(track: Track) {
  const prompt = track.text?.trim();
  return (
    track.music?.credits?.title?.trim() ||
    prompt?.split(/[\p{Sentence_Terminal}\n]\s*/u)[0]?.slice(0, 84) ||
    prompt?.slice(0, 84) ||
    track.audio_path ||
    track.id
  );
}
export function trackStyle(track: Track) {
  const preset = presets.find(
    (p) => p.prompt === track.text || p.prompt.replace(/^Instrumental, /, '') === track.text,
  );
  const d = track.music?.direction;
  const tempo = d?.bpm || preset?.bpm || track.text?.match(/\b(\d{2,3})\s*bpm\b/i)?.[1];
  return [
    d?.genre || preset?.genre,
    tempo && String(tempo).replace(/\s*bpm$/i, '') + ' BPM',
    d?.key,
  ]
    .filter(Boolean)
    .join(' · ');
}

export function directionText(direction: Direction) {
  return Object.entries(direction)
    .filter(([, v]) => v?.trim())
    .map(([k, v]) => k + ': ' + v.trim())
    .join(', ');
}
function Fields({
  fields,
  value,
  onChange,
}: {
  fields: Record<string, string>;
  value: Credits | Direction;
  onChange: (change: Record<string, string>) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,9rem),1fr))] gap-3">
      {Object.entries(fields).map(([key, label]) => (
        <label key={key} className="grid min-w-0 gap-1 text-xs text-muted-foreground">
          {label === 'BPM' ? label : t(label)}
          <Input
            dir="auto"
            maxLength={120}
            className="text-foreground"
            value={String(Reflect.get(value, key) ?? '')}
            onChange={(e) => onChange({ [key]: e.target.value })}
          />
        </label>
      ))}
    </div>
  );
}

export const colors = ['#885d96', '#ba535f', '#a87332', '#2c847a', '#4463af', '#7046ab', '#ae497d'];
export function CreditFields({
  credits,
  change,
}: {
  credits: Credits;
  change: (credits: Credits) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="space-y-3">
      <Fields
        fields={creditFields}
        value={credits}
        onChange={(part) => change({ ...credits, ...part })}
      />
      <div className="flex items-center gap-2 flex-wrap text-xs text-muted-foreground">
        {t('audiobook.cover')}
        {colors.map((color, index) => (
          <button
            key={color}
            type="button"
            aria-label={t('audiobook.cover') + ' ' + (index + 1)}
            aria-pressed={(credits.cover ?? 0) === index}
            onClick={() => change({ ...credits, cover: index })}
            style={{ background: index ? color : 'conic-gradient(' + colors.join(',') + ')' }}
            className="size-5 rounded-full aria-pressed:ring-2 ring-primary ring-offset-2 ring-offset-card"
          />
        ))}
      </div>
    </div>
  );
}

export function CreativeProfile({
  direction,
  credits,
  setDirection,
  setCredits,
}: {
  direction: Direction;
  credits: Credits;
  setDirection: (d: Direction) => void;
  setCredits: (c: Credits) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="rounded-2xl border bg-card divide-y">
      {(
        [
          ['music.direction', AudioLinesIcon, musicFields],
          ['music.singer', Mic2Icon, singerFields],
          ['audiobook.details', Disc3Icon, creditFields],
        ] as const
      ).map(([title, Icon, fields]) => {
        const creditsPanel = fields === creditFields;
        const summary = Object.keys(fields)
          .map((key) =>
            key === 'bpm' && direction.bpm
              ? direction.bpm.replace(/\s*bpm$/i, '') + ' BPM'
              : Reflect.get(creditsPanel ? credits : direction, key),
          )
          .filter(Boolean)
          .join(' · ');
        return (
          <details
            className="group"
            key={title}
            onToggle={(event) => {
              if (event.currentTarget.open)
                event.currentTarget.scrollIntoView?.({ block: 'nearest' });
            }}
          >
            <summary className="flex cursor-pointer items-center gap-2 px-4 py-3 list-none [&::-webkit-details-marker]:hidden">
              <Icon className="size-4 shrink-0 text-primary" />
              <span className="font-medium">{t(title)}</span>
              <span className="min-w-0 truncate text-muted-foreground text-xs group-open:invisible">
                {summary}
              </span>
              <ChevronDownIcon className="ms-auto size-4 shrink-0 text-muted-foreground group-open:rotate-180" />
            </summary>
            <div className="px-4 pb-4">
              {creditsPanel ? (
                <CreditFields credits={credits} change={setCredits} />
              ) : (
                <Fields
                  fields={fields}
                  value={direction}
                  onChange={(part) => setDirection({ ...direction, ...part })}
                />
              )}
            </div>
          </details>
        );
      })}
    </div>
  );
}
