import { VoicesFailed } from '@/components/voices-failed';
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { useVirtualizer } from '@tanstack/react-virtual';
import { CheckIcon, LoaderIcon, SearchIcon } from 'lucide-react';
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import type { ArchetypePage } from '@shared/api/archetypes-types';
import { apiJson } from '@/lib/api/client';
import { queryKeys } from '@/lib/query';
import { cn } from '@/lib/utils';

const GALLERY_PAGE = 60;
const ROW_HEIGHT = 28;
/** Lists up to this many rows render whole; longer ones mount only what shows. */
export const VOICE_LIST_VIRTUAL_ABOVE = 40;
const SEARCH_DELAY_MS = 150;

export interface VoiceGroup {
  label: string;
  options: readonly { id: string; name: string }[];
}

export type VoiceRow =
  | { kind: 'heading'; key: string; label: string }
  | { kind: 'status'; key: string; label: string }
  | { kind: 'voice'; key: string; id: string | null; name: string; gallery: boolean };

/**
 * The rows of the picker: the default, the user's voices matching `query`,
 * then gallery voices (already filtered by the server). Pure, for tests.
 */
export function voiceRows({
  query,
  defaultLabel,
  profiles,
  gallery,
  headings,
  extra,
}: {
  query: string;
  /** What no choice means here; omitted where a voice must be chosen. */
  defaultLabel?: string;
  profiles: readonly { id: string; name: string }[];
  /** More choices after the user's voices, under their own heading (e.g. presets). */
  extra?: VoiceGroup;
  gallery: readonly { id: string; name: string }[] | null;
  headings: { yours: string; gallery: string; loading: string; empty: string };
}): VoiceRow[] {
  const needle = query.trim().toLocaleLowerCase();
  const matches = (name: string) => !needle || name.toLocaleLowerCase().includes(needle);
  const rows: VoiceRow[] = [];
  if (defaultLabel !== undefined && matches(defaultLabel))
    rows.push({ kind: 'voice', key: 'default', id: null, name: defaultLabel, gallery: false });
  const own = profiles.filter((profile) => matches(profile.name));
  if (own.length) {
    rows.push({ kind: 'heading', key: 'h:yours', label: headings.yours });
    for (const profile of own)
      rows.push({
        kind: 'voice',
        key: 'p:' + profile.id,
        id: profile.id,
        name: profile.name,
        gallery: false,
      });
  }
  const extras = extra?.options.filter((option) => matches(option.name)) ?? [];
  if (extra && extras.length) {
    rows.push({ kind: 'heading', key: 'h:extra', label: extra.label });
    for (const option of extras)
      rows.push({
        kind: 'voice',
        key: 'x:' + option.id,
        id: option.id,
        name: option.name,
        gallery: false,
      });
  }
  if (gallery === null) {
    rows.push({ kind: 'heading', key: 'h:gallery', label: headings.gallery });
    rows.push({ kind: 'status', key: 'loading', label: headings.loading });
  } else if (gallery.length) {
    rows.push({ kind: 'heading', key: 'h:gallery', label: headings.gallery });
    for (const voice of gallery)
      rows.push({
        kind: 'voice',
        key: 'g:' + voice.id,
        id: voice.id,
        name: voice.name,
        gallery: true,
      });
  }
  if (!rows.some((row) => row.kind !== 'heading'))
    rows.push({ kind: 'status', key: 'empty', label: headings.empty });
  return rows;
}

function useDebounced<T>(value: T, ms: number) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

/**
 * Searchable voice list for Stories: the default voice, the user's voices and
 * the whole Voice Gallery. Typing filters the user's voices at once and
 * searches the gallery on the backend; the gallery loads page by page as the
 * list scrolls, and long lists mount only the rows in view. Picking a gallery
 * voice adds it to the user's voices first, so callers only ever get a profile
 * id (or null for the default).
 */
export function VoicePickList({
  label,
  profiles,
  value,
  defaultLabel,
  disabled,
  autoFocus,
  extra,
  onSelect,
}: {
  extra?: VoiceGroup;
  label: string;
  profiles: readonly { id: string; name: string }[];
  value: string | null;
  defaultLabel?: string;
  disabled?: boolean;
  autoFocus?: boolean;
  onSelect: (profileId: string | null) => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const listId = useId();
  const [query, setQuery] = useState('');
  const galleryQuery = useDebounced(query.trim(), SEARCH_DELAY_MS);
  const [adding, setAdding] = useState<string | null>(null);
  const [active, setActive] = useState(-1);
  const scroller = useRef<HTMLDivElement>(null);
  // A gallery pick still saving when the list closes is dropped: by the time it
  // finished, the story it was picked for may have moved on.
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  const catalogue = useInfiniteQuery({
    queryKey: ['voice-pick-gallery', galleryQuery],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) =>
      apiJson<ArchetypePage>(
        '/archetypes?' +
          new URLSearchParams({
            q: galleryQuery,
            offset: String(pageParam),
            limit: String(GALLERY_PAGE),
          }),
        { signal },
      ),
    getNextPageParam: (last) =>
      last.offset + last.items.length < last.total && last.items.length
        ? last.offset + last.items.length
        : undefined,
    staleTime: 300_000,
  });
  // Until the search settles the gallery shows as loading, so Enter can't pick
  // a voice found for the previous words. Pages already loaded stay when a
  // later page fails; a gallery that never loaded shows nothing rather than a
  // spinner forever, since the user's own voices still work.
  const settled = galleryQuery === query.trim();
  const gallery = useMemo(
    () =>
      !settled
        ? null
        : catalogue.data
          ? catalogue.data.pages.flatMap((page) => page.items)
          : catalogue.isError
            ? []
            : null,
    [settled, catalogue.isError, catalogue.data],
  );

  const rows = useMemo(
    () =>
      voiceRows({
        query,
        defaultLabel,
        profiles,
        gallery,
        extra,
        headings: {
          yours: t('voiceSelector.yourVoices'),
          gallery: t('voiceSelector.gallery'),
          loading: t('common.loading'),
          empty: t('common.no_matches'),
        },
      }),
    [query, defaultLabel, profiles, gallery, extra, t],
  );
  const choices = useMemo(
    () => rows.flatMap((row, index) => (row.kind === 'voice' ? [index] : [])),
    [rows],
  );

  const virtual = rows.length > VOICE_LIST_VIRTUAL_ABOVE;
  const virtualizer = useVirtualizer({
    count: virtual ? rows.length : 0,
    getScrollElement: () => scroller.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 10,
  });

  const loadMore = () => {
    const element = scroller.current;
    if (!element || !catalogue.hasNextPage || catalogue.isFetchingNextPage) return;
    if (element.scrollTop + element.clientHeight >= element.scrollHeight - ROW_HEIGHT * 12)
      void catalogue.fetchNextPage();
  };

  const pick = async (row: Extract<VoiceRow, { kind: 'voice' }>) => {
    if (disabled || adding) return;
    if (!row.gallery || !row.id) {
      onSelect(row.id);
      return;
    }
    setAdding(row.id);
    const current = new AbortController();
    pending.current = current;
    try {
      const result = await apiJson<{ profile_id: string }>(
        '/archetypes/' +
          encodeURIComponent(row.id) +
          '/use?' +
          new URLSearchParams({ name: row.name }),
        { method: 'POST', signal: current.signal },
      );
      await client.invalidateQueries({ queryKey: queryKeys.profiles });
      if (current.signal.aborted) return;
      onSelect(result.profile_id);
    } catch {
      // A save cancelled on our side may still have finished on the server.
      if (current.signal.aborted) void client.invalidateQueries({ queryKey: queryKeys.profiles });
      else toast.error(t('voiceSelector.addVoiceFailed'));
    } finally {
      if (pending.current === current) pending.current = null;
      if (!current.signal.aborted) setAdding(null);
    }
  };

  const move = (step: number) => {
    if (!choices.length) return;
    const at = choices.indexOf(active);
    const next = choices[Math.max(0, Math.min(choices.length - 1, at < 0 ? 0 : at + step))];
    setActive(next);
    if (virtual) virtualizer.scrollToIndex(next, { align: 'auto' });
    else document.getElementById(`${listId}-${next}`)?.scrollIntoView?.({ block: 'nearest' });
  };
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      move(event.key === 'ArrowDown' ? 1 : -1);
    } else if (event.key === 'Enter') {
      const row = rows[active] ?? rows[choices[0]];
      if (row?.kind !== 'voice') return;
      event.preventDefault();
      void pick(row);
    }
  };

  const renderRow = (row: VoiceRow, index: number) => {
    if (row.kind !== 'voice')
      return (
        <div
          role="presentation"
          className={cn(
            'flex h-7 items-center px-2 text-muted-foreground',
            row.kind === 'heading' ? 'text-[10px] font-medium uppercase tracking-wide' : 'text-xs',
          )}
        >
          {row.label}
        </div>
      );
    const selected = row.gallery ? false : row.id === value;
    return (
      <div
        id={`${listId}-${index}`}
        role="option"
        aria-selected={selected}
        aria-disabled={disabled || undefined}
        data-gallery={row.gallery || undefined}
        className={cn(
          'flex h-7 cursor-default items-center justify-between gap-2 rounded-md px-2 text-sm',
          selected && 'bg-secondary',
          index === active && 'bg-accent text-accent-foreground',
          !disabled && 'hover:bg-accent hover:text-accent-foreground',
          disabled && 'opacity-50',
        )}
        // Keep focus in the search box, so the keys keep working after a click.
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => void pick(row)}
      >
        <span className="truncate">{row.name}</span>
        {adding === row.id && row.gallery ? (
          <LoaderIcon
            className="size-3.5 shrink-0 animate-spin text-muted-foreground"
            aria-label={t('voiceSelector.addingVoice')}
          />
        ) : (
          selected && <CheckIcon className="size-3.5 shrink-0 text-primary" aria-hidden="true" />
        )}
      </div>
    );
  };

  return (
    <div className="space-y-1">
      <div className="relative">
        <SearchIcon
          aria-hidden="true"
          className="pointer-events-none absolute start-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground"
        />
        <input
          type="search"
          role="combobox"
          aria-expanded="true"
          aria-controls={listId}
          aria-activedescendant={active >= 0 ? `${listId}-${active}` : undefined}
          aria-label={t('common.search')}
          placeholder={t('common.search')}
          autoFocus={autoFocus}
          disabled={disabled}
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            setActive(-1);
            scroller.current?.scrollTo?.({ top: 0 });
          }}
          onKeyDown={onKeyDown}
          className="h-8 w-full rounded-md border border-input bg-transparent ps-7 pe-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
        />
      </div>
      <VoicesFailed />
      {catalogue.isError && !catalogue.data && (
        <p
          role="status"
          data-slot="gallery-error"
          className="m-0 flex items-center gap-2 px-1 text-xs text-muted-foreground"
        >
          <span className="min-w-0 flex-1">{t('voiceSelector.galleryFailed')}</span>
          <button
            type="button"
            className="shrink-0 rounded px-1.5 py-0.5 text-foreground underline-offset-2 hover:underline focus-visible:ring-2 focus-visible:ring-ring outline-none"
            onClick={() => void catalogue.refetch()}
          >
            {t('common.retry')}
          </button>
        </p>
      )}
      <div
        ref={scroller}
        id={listId}
        role="listbox"
        aria-label={label}
        aria-busy={catalogue.isFetching || undefined}
        onScroll={loadMore}
        className="max-h-64 overflow-y-auto overscroll-contain"
      >
        {virtual ? (
          <div className="relative" style={{ height: virtualizer.getTotalSize() }}>
            {virtualizer.getVirtualItems().map((item) => (
              <div
                key={rows[item.index].key}
                className="absolute inset-x-0"
                style={{ top: item.start, height: item.size }}
              >
                {renderRow(rows[item.index], item.index)}
              </div>
            ))}
          </div>
        ) : (
          rows.map((row, index) => <div key={row.key}>{renderRow(row, index)}</div>)
        )}
      </div>
    </div>
  );
}
