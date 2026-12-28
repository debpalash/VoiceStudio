import { useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import {
  LayoutGridIcon,
  ListIcon,
  ArrowDownAZIcon,
  ShuffleIcon,
  SkipBackIcon,
  SkipForwardIcon,
  RepeatIcon,
  Volume2Icon,
  InfoIcon,
  ListMusicIcon,
  SearchIcon,
  PlusIcon,
  Disc3Icon,
  LoaderCircleIcon,
  StarIcon,
} from 'lucide-react';
import { useHistory, useToggleStarred } from '@/hooks/use-history';
import { describeError } from '@/lib/api/client';
import { MusicExport, MusicPlayer } from './music-export';
import { formatClock } from '@/components/media-clock';
import { formatRelative } from '@/features/clone/format';
import { Link } from '@tanstack/react-router';
import { LoadFailed } from '@/components/load-failed';
import { Button, buttonVariants } from '@/components/ui/button';
import { PipelineFailure } from '@/components/pipeline-failure';

import { PresetArt, presets } from './music-presets';
import { TrackDetails } from './track-details';
import { colors, trackTitle, trackStyle, type Track } from './music-profile';
import { Input } from '@/components/ui/input';
import type { MediaPlayerInstance } from '@/components/media-player';
import { Popover, PopoverTrigger, PopoverContent } from '@/components/popover';
import { cn } from '@/lib/utils';

function Cover({ track, small = false }: { track: Track; small?: boolean }) {
  const hash = Array.from(track.id).reduce((n, c) => (n * 31 + c.charCodeAt(0)) >>> 0, 0);
  const tone = colors[track.music?.credits?.cover || hash % colors.length];
  const accent = colors[((hash % colors.length) + 3) % colors.length];
  const style = trackStyle(track).toLowerCase();
  const theme = presets.find((p) => style.includes(p.genre.toLowerCase())) ?? presets[hash % 5];
  if (theme)
    return (
      <span
        className={cn(
          'block overflow-hidden',
          small ? 'size-11 shrink-0 rounded-lg' : 'aspect-[1.55] w-full rounded-xl',
        )}
        style={{ background: tone }}
      >
        <PresetArt genre={theme.genre} paper={tone} ink={theme.ink} className="size-full" />
      </span>
    );
  const x = 46 + (hash % 125);
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 220 150"
      preserveAspectRatio="xMidYMid slice"
      className={small ? 'size-11 shrink-0 rounded-lg' : 'aspect-[1.55] w-full rounded-xl'}
      style={{ background: 'linear-gradient(135deg,' + tone + ',' + accent + ' 125%)' }}
    >
      <circle cx={x} cy={40 + (hash % 38)} r={29 + (hash % 19)} fill="#ffdfac" />
      {Array.from({ length: 4 }, (_, i) => (
        <path
          key={i}
          d={`M-5 ${68 + i * 15} Q55 ${((hash >> (i * 3)) & 63) + i * 21} 110 ${80 + i * 13} T230 ${60 + i * 22} V160 H-5Z`}
          fill="#100f29"
          opacity={0.28 + i * 0.14}
        />
      ))}
      {Array.from({ length: 14 }, (_, i) => (
        <path
          key={i}
          d={`M-10 ${85 + i * 4} Q80 ${58 + i * 6} 130 ${100 + i * 3} T240 ${58 + i * 5}`}
          fill="none"
          stroke="#fff4db"
          strokeWidth=".65"
          opacity=".42"
        />
      ))}
    </svg>
  );
}

export function MusicGallery({ compact = false }: { compact?: boolean } = {}) {
  const { t, i18n } = useTranslation();
  const history = useHistory('music');
  const star = useToggleStarred();
  const [selected, setSelected] = useState('');
  const [query, setQuery] = useState('');
  const [favorites, setFavorites] = useState(false);
  const [grid, setGrid] = useState(true);
  const [alphabetical, setAlphabetical] = useState(false);
  const [panel, setPanel] = useState<'lyrics' | 'details' | null>(null);
  const lyricDrafts = useRef(new Map<string, string>());
  const opener = useRef<HTMLButtonElement | null>(null);
  function closePanel() {
    setPanel(null);
    opener.current?.focus();
  }
  function togglePanel(key: 'lyrics' | 'details', button: HTMLButtonElement) {
    opener.current = button;
    setPanel(panel === key ? null : key);
  }
  const [shuffle, setShuffle] = useState(false);
  const [repeat, setRepeat] = useState(false);
  const [volume, setVolume] = useState(1);
  const [play, setPlay] = useState(false);
  const [collection, setCollection] = useState('');
  const player = useRef<MediaPlayerInstance>(null);
  const tracks: Track[] =
    history.data?.filter((item) => item.mode === 'music' && item.audio_path) ?? [];
  const track = tracks.find((item) => item.id === selected) ?? tracks[0];
  // A refresh that fails keeps the tracks, and the one that is playing.
  if (history.isError && !history.data)
    return (
      <PipelineFailure
        fallback={describeError(history.error)}
        action={<Button onClick={() => void history.refetch()}>{t('common.retry')}</Button>}
      />
    );
  if (!track)
    return (
      <div className="my-4 flex overflow-auto flex-col items-center gap-4 rounded-2xl border border-dashed bg-card/40 py-20 text-center text-muted-foreground">
        {history.isPending ? (
          <span role="status" className="flex items-center gap-2">
            <LoaderCircleIcon aria-hidden className="size-5 motion-safe:animate-spin" />
            {t('preferences.loading')}
          </span>
        ) : (
          <>
            {history.isError && <LoadFailed retry={() => void history.refetch()} />}
            <Disc3Icon aria-hidden className="size-16 rounded-2xl bg-primary/10 p-3 text-primary" />
            <h2 className="text-lg font-semibold text-foreground">{t('common.empty')}</h2>
            <Link to="/music/create" className={buttonVariants()}>
              {t('music.make')}
            </Link>
          </>
        )}
      </div>
    );
  const url = '/audio/' + encodeURIComponent(track.audio_path);
  const title = trackTitle(track);
  const collections = new Map<string, string>();
  for (const item of tracks) {
    for (const key of ['playlist', 'album', 'artist'] as const) {
      const name = item.music?.credits?.[key]?.trim();
      if (name) collections.set(key + ':' + name, t('music.' + key) + ' · ' + name);
    }
  }
  const visible = tracks.filter((item) => {
    if (favorites && !item.starred) return false;
    const meta = item.music;
    if (
      collections.has(collection) &&
      !Object.entries(meta?.credits ?? {}).some(
        ([key, value]) => key + ':' + String(value).trim() === collection,
      )
    )
      return false;
    return [
      item.text,
      meta?.lyrics,
      trackStyle(item),
      ...Object.values(meta?.direction ?? {}),
      ...Object.values(meta?.credits ?? {}),
    ]
      .join(' ')
      .toLowerCase()
      .includes(query.trim().toLowerCase());
  });
  if (alphabetical)
    visible.sort((a, b) => trackTitle(a).localeCompare(trackTitle(b), i18n.language));
  function choose(id: string) {
    setPlay(!!player.current && !player.current.paused);
    setSelected(id);
  }
  function step(delta: number, ended = false) {
    if (!visible.length) return;
    const index = visible.findIndex((v) => v.id === track.id);
    const offset =
      shuffle && delta > 0 && visible.length > 1
        ? 1 + Math.floor(Math.random() * (visible.length - 1))
        : delta;
    if (ended && !shuffle && index === visible.length - 1) return;
    const next = visible[index < 0 ? 0 : (index + offset + visible.length) % visible.length];
    if (next.id === track.id) return;
    setPlay(true);
    setSelected(next.id);
  }
  return (
    <div className="@container flex min-h-0 flex-1 flex-col gap-3 py-3">
      {history.isError && <LoadFailed retry={() => void history.refetch()} />}
      <div className={cn('flex flex-wrap items-center gap-2', panel && '@max-[44rem]:hidden')}>
        {!compact && (
          <Link to="/music/create" className={buttonVariants({ size: 'sm' })}>
            <PlusIcon />
            {t('music.make')}
          </Link>
        )}
        <Button
          size="sm"
          variant={favorites ? 'secondary' : 'ghost'}
          aria-pressed={favorites}
          onClick={() => setFavorites(!favorites)}
        >
          <StarIcon fill={favorites ? 'currentColor' : 'none'} />
          {t('gallery.favorites')}
        </Button>
        <label className="relative ms-auto min-w-0 flex-1 basis-24 @min-[40rem]:max-w-72">
          <SearchIcon className="pointer-events-none absolute start-2 top-2 size-4 text-muted-foreground" />
          <Input
            type="search"
            aria-label={t('common.search')}
            className="ps-8"
            value={query}
            placeholder={t('common.search')}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
        <Button
          variant={alphabetical ? 'secondary' : 'ghost'}
          size="icon"
          aria-label={t('cloneFlow.sort_name')}
          title={t('cloneFlow.sort_name')}
          aria-pressed={alphabetical}
          onClick={() => setAlphabetical(!alphabetical)}
        >
          <ArrowDownAZIcon />
        </Button>
        <Button
          variant="ghost"
          size="icon"
          aria-label={t(grid ? 'segmentEditing.view_list' : 'projects.card_grid')}
          onClick={() => setGrid(!grid)}
        >
          {grid ? <ListIcon /> : <LayoutGridIcon />}
        </Button>
      </div>
      {collections.size > 0 && (
        <div
          className={cn(
            'studio-scrollbar flex shrink-0 gap-2 overflow-x-auto pb-1',
            panel && '@max-[44rem]:hidden',
          )}
        >
          <Button
            size="xs"
            variant={collections.has(collection) ? 'ghost' : 'secondary'}
            onClick={() => setCollection('')}
          >
            {t('gallery.all')}
          </Button>
          {Array.from(collections, ([id, label]) => (
            <Button
              key={id}
              size="xs"
              variant={collection === id ? 'secondary' : 'ghost'}
              aria-pressed={collection === id}
              onClick={() => setCollection(id)}
            >
              {label}
            </Button>
          ))}
        </div>
      )}
      <div className="flex min-h-0 flex-1 gap-4">
        <div
          className={cn(
            'studio-scrollbar min-w-0 flex-1 overflow-auto p-1',
            panel && '@max-[44rem]:hidden',
          )}
        >
          {!visible.length && (
            <p role="status" className="my-12 text-center text-sm text-muted-foreground">
              {t('common.no_matches')}
            </p>
          )}
          <div
            className={
              grid
                ? 'grid grid-cols-[repeat(auto-fill,minmax(min(100%,12rem),1fr))] gap-4'
                : 'space-y-1'
            }
          >
            {visible.map((item) => {
              const active = track.id === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-pressed={active}
                  className={cn(
                    'relative flex min-w-0 w-full rounded-2xl p-2 gap-2 text-start text-sm hover:bg-muted focus-visible:outline-ring aria-pressed:bg-primary/10 aria-pressed:ring-1 aria-pressed:ring-primary/45',
                    grid ? 'flex-col' : 'items-center gap-3',
                  )}
                  onClick={() => choose(item.id)}
                >
                  <Cover track={item} small={!grid} />
                  <span className={grid ? 'w-full px-1 pb-1' : 'min-w-0 flex-1'}>
                    <bdi className="block truncate font-medium">{trackTitle(item)}</bdi>
                    <span className="block truncate text-xs text-muted-foreground">
                      {[item.music?.credits?.artist, trackStyle(item)]
                        .filter(Boolean)
                        .join(' · ') || formatRelative(item.created_at, i18n.language)}
                    </span>
                  </span>
                  {!!item.starred && (
                    <StarIcon
                      className={cn(
                        'size-4 shrink-0',
                        grid && 'absolute start-4 top-4 text-white drop-shadow',
                      )}
                      fill="currentColor"
                    />
                  )}
                  <span
                    className={cn(
                      'text-xs tabular-nums',
                      grid
                        ? 'absolute end-4 top-4 rounded-md bg-black/60 text-white px-1.5 py-0.5'
                        : 'text-muted-foreground',
                    )}
                  >
                    {formatClock(item.duration_seconds ?? 0)}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
        {panel && (
          <TrackDetails
            lyricDrafts={lyricDrafts}
            key={track.id}
            track={track}
            tracks={tracks}
            select={choose}
            close={closePanel}
            panel={panel}
          />
        )}
      </div>
      <section className="shrink-0 space-y-2 rounded-2xl border bg-card p-3">
        <div className="flex items-center gap-1">
          <div className="me-auto flex min-w-0 items-center gap-3 text-start">
            <Cover track={track} small />
            <span className="min-w-0">
              <bdi className="block truncate font-medium text-sm">{title}</bdi>
              <span className="block truncate text-xs text-muted-foreground">
                {track.music?.credits?.artist ||
                  trackStyle(track) ||
                  formatRelative(track.created_at, i18n.language)}
              </span>
            </span>
          </div>
          {/* The model's licence asks for this link wherever its music is played. */}
          <a
            className="shrink-0 px-1 text-xs text-muted-foreground underline-offset-4 hover:underline"
            href="https://acemusic.ai"
            target="_blank"
            rel="noopener noreferrer"
          >
            ACE Music
          </a>
          <Button
            variant="ghost"
            size="icon"
            disabled={star.isPending}
            aria-label={t(track.starred ? 'clone.history_unstar' : 'clone.history_star')}
            aria-pressed={!!track.starred}
            onClick={() => star.mutate({ id: track.id, starred: !track.starred })}
          >
            <StarIcon fill={track.starred ? 'currentColor' : 'none'} />
          </Button>
          <MusicExport id={track.id} iconOnly />
          {(
            [
              ['lyrics', 'music.words', ListMusicIcon],
              ['details', 'clone.details', InfoIcon],
            ] as const
          ).map(([key, label, Icon]) => (
            <Button
              key={key}
              variant={panel === key ? 'secondary' : 'ghost'}
              size="sm"
              aria-expanded={panel === key}
              aria-label={t(label)}
              title={t(label)}
              onClick={(e) => togglePanel(key, e.currentTarget)}
            >
              <Icon />
              <span className="hidden @min-[26rem]:inline">{t(label)}</span>
            </Button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-1">
          <Button
            size="icon-sm"
            variant={shuffle ? 'secondary' : 'ghost'}
            aria-pressed={shuffle}
            aria-label={t('music.shuffle')}
            title={t('music.shuffle')}
            onClick={() => setShuffle(!shuffle)}
          >
            <ShuffleIcon />
          </Button>
          <Button
            size="icon-sm"
            variant="ghost"
            disabled={!visible.some((item) => item.id !== track.id)}
            aria-label={t('music.previous')}
            onClick={() => step(-1)}
          >
            <SkipBackIcon />
          </Button>
          <MusicPlayer
            key={track.id}
            playerRef={player}
            className="min-w-0 flex-1 basis-48 @max-[32rem]:order-first @max-[32rem]:basis-full"
            compact
            durationHint={track.duration_seconds ?? undefined}
            height={36}
            src={url}
            source="music-gallery"
            autoPlay={play}
            loop={repeat}
            onEnded={() => {
              if (!repeat) step(1, true);
            }}
            onCanPlay={() => {
              if (player.current) player.current.volume = volume;
            }}
            continueAs={{ title, kind: 'music' }}
          />
          <Button
            size="icon-sm"
            variant="ghost"
            disabled={!visible.some((item) => item.id !== track.id)}
            aria-label={t('music.next')}
            onClick={() => step(1)}
          >
            <SkipForwardIcon />
          </Button>
          <Button
            size="icon-sm"
            variant={repeat ? 'secondary' : 'ghost'}
            aria-pressed={repeat}
            aria-label={t('trimmer.loop_preview')}
            onClick={() => setRepeat(!repeat)}
          >
            <RepeatIcon />
          </Button>
          <Popover>
            <PopoverTrigger
              className={buttonVariants({ variant: 'ghost', size: 'icon-sm' })}
              aria-label={t('player.volume')}
            >
              <Volume2Icon />
            </PopoverTrigger>
            <PopoverContent align="end" side="top" className="p-3">
              <input
                aria-label={t('player.volume')}
                type="range"
                min={0}
                max={1}
                step={0.01}
                value={volume}
                onChange={(e) => {
                  const next = Number(e.target.value);
                  setVolume(next);
                  if (player.current) player.current.volume = next;
                }}
              />
            </PopoverContent>
          </Popover>
        </div>
      </section>
    </div>
  );
}
