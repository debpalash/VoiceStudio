import { useEffect, useMemo, useState } from 'react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import {
  BotIcon,
  CheckIcon,
  FingerprintIcon,
  PlayIcon,
  RefreshCwIcon,
  SparklesIcon,
  SquareIcon,
  TriangleAlertIcon,
  UsersRoundIcon,
} from 'lucide-react';
import { getBridge } from '@/components/bridge';
import { Button } from '@/components/ui/button';
import { Progress } from '@/components/ui/progress';
import { secondsLeft } from '@/features/dub/agent-batches';
import { formatElapsed } from '@/lib/format-elapsed';
import { cn } from '@/lib/utils';
import { useVisibleInterval } from '@/lib/visible-interval';
import { castColor } from './cast-color';
import {
  clearDetection,
  detection,
  pauseDetection,
  resumeDetection,
  startDetection,
  type Detection,
} from './character-detect';
import { castToStory, type VoiceProfile } from './character-voices';
import { ChipPopover } from './story-chips';
import type { Character, Draft, Line } from './longform-session';
import type { RepairAgentId, RepairAgentInfo } from '../../../../preload/index.d';

const AGENT_KEY = 'voicestudio.cast-agent';
/** Agents the user has already agreed to send story text to. */
const AGREED_KEY = 'voicestudio.cast-agent-agreed';

const stored = (key: string) => {
  try {
    return localStorage.getItem(key) ?? '';
  } catch {
    return '';
  }
};
const store = (key: string, value: string) => {
  try {
    localStorage.setItem(key, value);
  } catch {
    // The choice still holds for this session.
  }
};

/** The installed agent CLIs, or null while they are being looked for. */
function useAgents() {
  const [agents, setAgents] = useState<RepairAgentInfo[] | null>(null);
  const load = (refresh = false) => {
    const bridge = getBridge();
    if (!bridge) return;
    void bridge.repair
      .list({ refresh })
      .then((found) => setAgents(found.filter((agent) => agent.available)))
      .catch(() => setAgents([]));
  };
  useEffect(() => load(), []);
  return [agents, () => load(true)] as const;
}

/** The run that belongs to the text now in the box, if there is one. */
export function useDetection(script: string): Detection | null {
  const state = useStore(detection);
  const mine = state.status !== 'idle' && state.source === script;
  // A run for some other text (another project was opened) is not this story's.
  useEffect(() => {
    if (state.status !== 'idle' && state.source !== script) clearDetection();
  }, [state.status, state.source, script]);
  return mine ? state : null;
}

const TRAITS = {
  female: 'stories.detectFemale',
  male: 'stories.detectMale',
  child: 'stories.detectChild',
  teen: 'stories.detectTeen',
  young: 'stories.detectYoung',
  adult: 'stories.detectAdult',
  elderly: 'stories.detectElderly',
} as const;

/** "Young adult · Female · warm, quick", from whatever the text gave away. */
export function useTraits() {
  const { t } = useTranslation();
  return (character: Pick<Character, 'age' | 'gender' | 'about'>) =>
    [
      character.age && t(TRAITS[character.age]),
      character.gender && t(TRAITS[character.gender]),
      character.about,
    ]
      .filter(Boolean)
      .join(' · ');
}

/**
 * The offer to find characters with an agent, shown under pasted text that has
 * quoted dialogue. Sending text to an agent is the user's call each first time:
 * the button asks before it sends.
 */
export function DetectOffer({
  script,
  quotes,
  disabled,
}: {
  script: string;
  quotes: number;
  disabled: boolean;
}) {
  const { t, i18n } = useTranslation();
  const [agents, refresh] = useAgents();
  const [choice, setChoice] = useState(() => stored(AGENT_KEY));
  const [asking, setAsking] = useState(false);
  if (!getBridge() || !quotes) return null;
  const agent = agents?.find((item) => item.id === choice) ?? agents?.[0];
  const agreed = (id: RepairAgentId) => stored(AGREED_KEY).split(',').includes(id);
  const begin = () => {
    if (!agent) return;
    if (!agreed(agent.id)) store(AGREED_KEY, [stored(AGREED_KEY), agent.id].join(','));
    setAsking(false);
    startDetection(script, agent.id, i18n.language);
  };
  return (
    <section
      data-slot="detect-offer"
      aria-label={t('stories.detectTitle')}
      className="relative overflow-hidden rounded-lg border border-primary/25 bg-linear-to-br from-primary/8 via-transparent to-transparent p-3"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-primary/12 text-primary">
          <UsersRoundIcon className="size-4" aria-hidden="true" />
        </span>
        <div className="min-w-48 flex-1">
          <p className="flex items-center gap-2 text-sm font-medium">
            {t('stories.detectTitle')}
            <span className="rounded-full bg-primary/12 px-1.5 py-px text-[11px] font-normal text-primary tabular-nums">
              {t('stories.detectQuotes', { count: quotes.toLocaleString() })}
            </span>
          </p>
          <p className="text-xs leading-relaxed text-muted-foreground">
            {t('stories.detectPitch')}
          </p>
        </div>
        {agent && agents && agents.length > 1 && !asking && (
          <ChipPopover
            label={t('stories.detectAgent', { agent: agent.label })}
            icon={BotIcon}
            disabled={disabled}
            className="h-8 px-2"
            contentClassName="w-48 p-1"
            content={(close) => (
              <div role="listbox" aria-label={t('stories.detectAgent', { agent: agent.label })}>
                {agents.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    role="option"
                    aria-selected={item.id === agent.id}
                    className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-start text-sm outline-none hover:bg-accent focus-visible:bg-accent"
                    onClick={() => {
                      setChoice(item.id);
                      store(AGENT_KEY, item.id);
                      close();
                    }}
                  >
                    <span className="min-w-0 flex-1 truncate">{item.label}</span>
                    {item.id === agent.id && <CheckIcon className="size-3.5" aria-hidden="true" />}
                  </button>
                ))}
              </div>
            )}
          >
            {agent.label}
          </ChipPopover>
        )}
        {agent && !asking && (
          <Button
            size="sm"
            disabled={disabled}
            onClick={() => (agreed(agent.id) ? begin() : setAsking(true))}
          >
            <SparklesIcon />
            {t('stories.detectStart')}
          </Button>
        )}
        {agents && !agent && (
          <Button size="sm" variant="outline" onClick={refresh}>
            <RefreshCwIcon />
            {t('common.refresh')}
          </Button>
        )}
      </div>
      {agents && !agent && (
        <p className="mt-2 text-xs text-muted-foreground">{t('stories.detectNoAgent')}</p>
      )}
      {agent && asking && (
        <div
          role="group"
          aria-label={t('stories.detectConfirm', { agent: agent.label })}
          className="mt-3 flex flex-wrap items-center gap-2 rounded-md border border-border/60 bg-background/60 p-2 animate-in fade-in slide-in-from-top-1 duration-200 motion-reduce:animate-none"
        >
          <p className="min-w-48 flex-1 text-xs leading-relaxed">
            {t('stories.detectSends', { agent: agent.label })}
          </p>
          <Button size="sm" variant="ghost" onClick={() => setAsking(false)}>
            {t('common.cancel')}
          </Button>
          <Button size="sm" autoFocus disabled={disabled} onClick={begin}>
            {t('stories.detectConfirm', { agent: agent.label })}
          </Button>
        </div>
      )}
      {agent && !asking && agreed(agent.id) && (
        <p className="mt-2 text-[11px] text-muted-foreground">
          {t('stories.detectSends', { agent: agent.label })}
        </p>
      )}
    </section>
  );
}

/** A character as a coloured pill with how many lines they have so far. */
function CastChip({ name, color, lines }: { name: string; color?: string; lines: number }) {
  return (
    <li
      dir="auto"
      className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-border/60 bg-background/50 py-0.5 ps-2 pe-1 text-xs animate-in fade-in zoom-in-90 duration-300 motion-reduce:animate-none"
    >
      <span
        aria-hidden="true"
        className="size-2 shrink-0 rounded-full bg-muted-foreground/50"
        style={color ? { backgroundColor: color } : undefined}
      />
      <span className="truncate">{name}</span>
      <span className="rounded-full bg-muted px-1.5 text-[11px] text-muted-foreground tabular-nums">
        {lines.toLocaleString()}
      </span>
    </li>
  );
}

/**
 * A character-detection run, in the place of the text box: live while the
 * agent reads, then the cast it found, ready to add to the story.
 */
export function DetectStage({
  run,
  draft,
  profiles,
  disabled,
  onAdd,
}: {
  run: Detection;
  draft: Draft;
  profiles: readonly VoiceProfile[];
  disabled: boolean;
  onAdd: (result: { cast: Character[]; lines: Line[]; characters: number }) => void;
}) {
  const { t } = useTranslation();
  const [now, setNow] = useState(Date.now());
  const running = run.status === 'running';
  useVisibleInterval(() => setNow(Date.now()), 1000, running);

  const total = run.batches.reduce((sum, batch) => sum + batch.quotes, 0);
  const quotesIn = (batches: number) =>
    run.batches.slice(0, batches).reduce((sum, batch) => sum + batch.quotes, 0);
  const done = quotesIn(run.done);
  const kept = quotesIn(run.resumedAt);
  const elapsed = Math.max(0, Math.floor(((run.endedAt ?? now) - run.startedAt) / 1000));
  const left = running ? secondsLeft(done - kept, total - kept, elapsed) : null;
  const totalElapsed = elapsed + Math.floor(run.spent / 1000);
  const percent = total ? (done / total) * 100 : 0;
  // What adding now would put in the story, so colours and voices shown here are the real ones.
  const result = useMemo(
    () => castToStory(run.spans, run.speakers, run.characters, draft.cast, [...profiles]),
    [run.spans, run.speakers, run.characters, draft.cast, profiles],
  );
  const member = (name: string) =>
    result.cast.find((c) => c.name.trim().toLowerCase() === name.trim().toLowerCase());
  const color = (name: string) => castColor(result.cast, member(name)?.id);
  const ranked = [...run.characters].sort((a, b) => b.lines - a.lines);
  const unsure = Object.values(run.speakers).filter((name) => name === 'Narrator').length;
  const agent = run.agent ?? '';
  const add = () => {
    clearDetection();
    onAdd({ ...result, characters: run.characters.length });
  };

  if (run.status === 'review') {
    return (
      <section data-slot="detect-review" className="space-y-3" aria-live="polite">
        <header className="flex items-center gap-3">
          <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-success/15 text-success animate-in zoom-in-50 duration-300 motion-reduce:animate-none">
            <CheckIcon className="size-4" aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium">
              {ranked.length
                ? t('stories.detectDone', { count: ranked.length.toLocaleString() })
                : t('stories.detectNobody')}
            </p>
            <p className="truncate text-xs text-muted-foreground tabular-nums">
              {[
                t('stories.detectSpoken', { count: (done - unsure).toLocaleString() }),
                formatElapsed(totalElapsed),
              ].join(' · ')}
            </p>
          </div>
        </header>
        <CastTable ranked={ranked} result={result} profiles={profiles} />
        {unsure > 0 && (
          <p className="text-xs text-muted-foreground">
            {t('stories.detectUnsure', { count: unsure.toLocaleString() })}
          </p>
        )}
        <footer className="flex flex-wrap items-center gap-2 border-t border-border/40 pt-3">
          <Button size="sm" disabled={disabled} onClick={add}>
            <UsersRoundIcon />
            {t('stories.detectAdd')}
            <span
              aria-hidden="true"
              className="rounded bg-primary-foreground/15 px-1 text-[11px] tabular-nums"
            >
              {result.lines.length.toLocaleString()}
            </span>
          </Button>
          <Button size="sm" variant="ghost" onClick={clearDetection}>
            {t('stories.detectDiscard')}
          </Button>
          <p className="ms-auto text-[11px] text-muted-foreground">{t('stories.detectAfter')}</p>
        </footer>
      </section>
    );
  }

  return (
    <section data-slot="detect-run" className="space-y-3">
      <header className="flex items-center gap-3">
        <span
          className={cn(
            'relative flex size-8 shrink-0 items-center justify-center rounded-full',
            running ? 'bg-primary/12 text-primary' : 'bg-warning/15 text-warning',
          )}
        >
          {running && (
            <span
              aria-hidden="true"
              className="absolute inset-0 rounded-full bg-primary/20 animate-ping [animation-duration:2.2s] motion-reduce:hidden"
            />
          )}
          {running ? (
            <SparklesIcon className="relative size-4" aria-hidden="true" />
          ) : run.error ? (
            <TriangleAlertIcon className="size-4" aria-hidden="true" />
          ) : (
            <SquareIcon className="size-3.5" aria-hidden="true" />
          )}
        </span>
        <div className="min-w-0 flex-1" role="status">
          <p className="truncate text-sm font-medium">
            {running
              ? t('stories.detectRunning')
              : run.error
                ? t('stories.detectFailed')
                : t('stories.detectPaused')}
            <span className="font-normal text-muted-foreground"> · {agentLabel(agent)}</span>
          </p>
          <p className="truncate text-xs text-muted-foreground tabular-nums">
            {[
              t('stories.detectProgress', {
                done: done.toLocaleString(),
                total: total.toLocaleString(),
              }),
              formatElapsed(totalElapsed),
              left === null ? '' : t('audiobook.eta', { time: formatElapsed(left) }),
            ]
              .filter(Boolean)
              .join(' · ')}
          </p>
        </div>
        {running && done > 0 && (
          <span className="shrink-0 text-lg font-semibold tabular-nums" aria-hidden="true">
            {Math.round(percent)}%
          </span>
        )}
        {running && (
          <Button size="sm" variant="outline" onClick={pauseDetection}>
            <SquareIcon />
            {t('common.stop')}
          </Button>
        )}
      </header>
      <Progress
        value={running && done === kept ? null : percent}
        aria-label={t('stories.detectRunning')}
        className={cn(!running && 'opacity-50')}
      />
      {run.error && (
        <p role="alert" className="text-xs text-destructive">
          {run.error}
        </p>
      )}

      <div className="grid gap-3 @2xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="space-y-1.5">
          <p className="text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
            {t('stories.detectCastSoFar')}
          </p>
          {ranked.length ? (
            <ul className="flex flex-wrap gap-1.5">
              {ranked.map((character) => (
                <CastChip
                  key={character.name}
                  name={character.name}
                  color={color(character.name)}
                  lines={character.lines}
                />
              ))}
            </ul>
          ) : (
            <p className="text-xs text-muted-foreground">{t('stories.detectReading')}</p>
          )}
        </div>
        <ol
          aria-hidden="true"
          className="min-h-18 space-y-1 overflow-hidden rounded-lg border border-border/50 bg-background/40 p-2"
        >
          {run.recent.map((line) => (
            <li
              key={line.id}
              className="grid grid-cols-[minmax(0,7rem)_minmax(0,1fr)] gap-2 text-xs animate-in fade-in slide-in-from-bottom-1 duration-300 motion-reduce:animate-none"
            >
              <span
                dir="auto"
                className="truncate font-medium text-muted-foreground"
                style={color(line.name) ? { color: color(line.name) } : undefined}
              >
                {line.name}
              </span>
              <span dir="auto" className="truncate text-foreground/85">
                {line.text}
              </span>
            </li>
          ))}
          {!run.recent.length &&
            [72, 54, 63].map((width) => (
              <li
                key={width}
                className="h-4 animate-pulse rounded bg-muted/60 motion-reduce:animate-none"
                style={{ width: `${width}%` }}
              />
            ))}
        </ol>
      </div>

      {!running && (
        <footer className="flex flex-wrap items-center gap-2 border-t border-border/40 pt-3">
          <Button size="sm" disabled={disabled} onClick={() => resumeDetection()}>
            <PlayIcon />
            {run.error ? t('common.retry') : t('common.resume')}
          </Button>
          {done > 0 && (
            <Button size="sm" variant="outline" disabled={disabled} onClick={add}>
              <UsersRoundIcon />
              {t('stories.detectUsePartial')}
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={clearDetection}>
            {t('stories.detectDiscard')}
          </Button>
        </footer>
      )}
    </section>
  );
}

const AGENT_LABELS: Record<string, string> = {
  codex: 'Codex',
  claude: 'Claude Code',
  opencode: 'OpenCode',
  pi: 'Pi',
};
const agentLabel = (id: string) => AGENT_LABELS[id] ?? id;

/** The cast a finished run found: who they are, how much they say, and the voice each would get. */
function CastTable({
  ranked,
  result,
  profiles,
}: {
  ranked: Detection['characters'];
  result: { cast: Character[] };
  profiles: readonly VoiceProfile[];
}) {
  const { t } = useTranslation();
  const traits = useTraits();
  if (!ranked.length) return null;
  const most = Math.max(...ranked.map((character) => character.lines));
  return (
    <ul className="studio-scrollbar max-h-72 divide-y divide-border/40 overflow-auto rounded-lg border border-border/50 bg-background/40">
      {ranked.map((character, index) => {
        const member = result.cast.find(
          (c) => c.name.trim().toLowerCase() === character.name.trim().toLowerCase(),
        );
        const voice = profiles.find((profile) => profile.id === member?.profileId)?.name;
        const tint = castColor(result.cast, member?.id);
        return (
          <li
            key={character.name}
            className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-0.5 px-3 py-2 animate-in fade-in slide-in-from-bottom-1 fill-mode-backwards duration-300 motion-reduce:animate-none"
            style={{ animationDelay: `${Math.min(index, 10) * 40}ms` }}
          >
            <span
              aria-hidden="true"
              className="row-span-2 flex size-8 items-center justify-center rounded-full bg-muted text-xs font-semibold text-background"
              style={tint ? { backgroundColor: tint } : undefined}
            >
              {[...character.name.trim()][0]?.toUpperCase()}
            </span>
            <p dir="auto" className="truncate text-sm font-medium">
              {character.name}
            </p>
            <span
              className={cn(
                'inline-flex max-w-40 items-center gap-1 rounded-md px-1.5 py-0.5 text-xs',
                voice ? 'bg-muted/60' : 'text-muted-foreground',
              )}
              title={t('stories.voiceChip', { name: voice ?? t('stories.defaultVoice') })}
            >
              <FingerprintIcon className="size-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate">{voice ?? t('stories.defaultVoice')}</span>
            </span>
            <p dir="auto" className="truncate text-xs text-muted-foreground">
              {traits(character) || character.sample}
            </p>
            <span
              className="flex items-center justify-end gap-1.5 text-[11px] text-muted-foreground tabular-nums"
              title={t('stories.detectSpoken', { count: character.lines.toLocaleString() })}
            >
              <span aria-hidden="true" className="h-1 w-12 overflow-hidden rounded-full bg-muted">
                <span
                  className="block h-full rounded-full bg-muted-foreground/60"
                  style={{
                    width: `${(character.lines / most) * 100}%`,
                    ...(tint ? { backgroundColor: tint } : {}),
                  }}
                />
              </span>
              <span className="sr-only">
                {t('stories.detectSpoken', { count: character.lines.toLocaleString() })}
              </span>
              <span aria-hidden="true">{character.lines.toLocaleString()}</span>
            </span>
          </li>
        );
      })}
    </ul>
  );
}
