import { useLayoutEffect, useRef, useState } from 'react';
import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { CheckIcon, HistoryIcon, LibraryIcon, SearchIcon, StarIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { Archetype, ArchetypeCategory, ArchetypePage } from '@shared/api/archetypes-types';
import { LibraryEmptyState } from '@/components/library-empty-state';
import { PipelineFailure } from '@/components/pipeline-failure';
import { Button, buttonVariants } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { VirtualGrid } from '@/components/virtual-list';
import { WorkspaceSearch } from '@/components/workspace-search';
import { GalleryPageEnd, useGalleryPreviews } from '@/features/gallery/gallery-grid';
import { favoriteCatalogue } from '@/features/gallery/favorites';
import { apiJson, describeError } from '@/lib/api/client';
import { galleryPreviewPath, VoicePreview } from '@/components/voice-preview';
import { cn } from '@/lib/utils';
import { ActiveVoiceFilters, VoiceFilters, type VoiceFacets } from './voice-filters';
import { useRecentVoices } from './gallery-takes';
import { useFavoriteVoices } from './use-favorite-voices';
import { VoiceAvatar, VoiceDetails } from './voice-identity';

type View = 'all' | 'favorites' | 'recent';
const VIEWS = [
  ['all', 'nav.gallery', LibraryIcon],
  ['favorites', 'gallery.favorites', StarIcon],
  ['recent', 'languagePicker.recent', HistoryIcon],
] as const;

/** The Gallery's own filters, applied to the short list of recent voices. */
function matches(voice: Archetype, query: string, category: string, facets: VoiceFacets) {
  return (
    (!query || `${voice.name} ${voice.instruct}`.toLowerCase().includes(query.toLowerCase())) &&
    (!category || voice.use_case === category) &&
    Object.entries(facets).every(
      ([key, value]) => String(voice.facets[key as keyof typeof voice.facets]) === value,
    )
  );
}

/** The Voice Gallery as a compact picker: search, filter by use, preview, choose. */
export function GalleryVoiceList({
  selectedId,
  disabled,
  onSelect,
}: {
  selectedId: string | null;
  disabled: boolean;
  onSelect: (voice: Archetype) => void;
}) {
  const { t } = useTranslation();
  const scrollRef = useRef<HTMLDivElement>(null);
  const { pinnedKeys, setPending, setPlaying } = useGalleryPreviews();
  const [view, setView] = useState<View>('all');
  const { favorites, toggle } = useFavoriteVoices();
  const recent = useRecentVoices(view === 'recent');
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('');
  const [facets, setFacets] = useState<VoiceFacets>({});
  const query = search.trim();
  const filtered = Boolean(query || category || Object.keys(facets).length);
  useLayoutEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [view, query, category, facets]);
  // Same query keys as the Gallery page, so both share one cached catalogue.
  const categories = useQuery({
    queryKey: ['archetype-categories'],
    queryFn: ({ signal }) => apiJson<ArchetypeCategory[]>('/archetypes/categories', { signal }),
    staleTime: 300000,
  });
  const catalogue = useInfiniteQuery({
    queryKey: ['archetypes', query, category, facets],
    enabled: view === 'all',
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) =>
      apiJson<ArchetypePage>(
        '/archetypes?' +
          new URLSearchParams({
            ...facets,
            q: query,
            use_case: category,
            offset: String(pageParam),
            limit: '60',
          }),
        { signal },
      ),
    getNextPageParam: (last) =>
      last.offset + last.items.length < last.total && last.items.length
        ? last.offset + last.items.length
        : undefined,
    placeholderData: keepPreviousData,
    staleTime: 300000,
  });
  const starred = useQuery({
    queryKey: ['archetypes-favorites', query, category, facets],
    queryFn: ({ signal }) => favoriteCatalogue({ ...facets, q: query, use_case: category }, signal),
    enabled: view === 'favorites' && favorites.length > 0,
    staleTime: 300000,
  });
  const source =
    view === 'all'
      ? catalogue
      : view === 'favorites'
        ? { ...starred, isPending: starred.isLoading }
        : { error: recent.error, isPending: recent.pending, isFetching: recent.pending };
  const voices =
    view === 'all'
      ? (catalogue.data?.pages.flatMap((page) => page.items) ?? [])
      : view === 'favorites'
        ? (starred.data ?? []).filter((voice) => favorites.includes(voice.id))
        : recent.voices.filter((voice) => matches(voice, query, category, facets));
  const total = view === 'all' ? (catalogue.data?.pages[0]?.total ?? 0) : voices.length;
  const settled = !source.isPending && !source.error;
  const reset = () => {
    setSearch('');
    setCategory('');
    setFacets({});
  };
  return (
    <aside
      aria-label={t('cloneFlow.choose_voice')}
      className="flex w-88 shrink-0 flex-col border-e border-border/60 @max-[48rem]:h-2/5 @max-[48rem]:w-full @max-[48rem]:border-e-0 @max-[48rem]:border-b"
    >
      <div className="studio-scrollbar max-h-[calc(100%-4rem)] shrink-0 space-y-2 overflow-y-auto px-3 pt-4 pb-2 @max-[48rem]:grid @max-[48rem]:grid-cols-[1fr_auto] @max-[48rem]:items-center @max-[48rem]:gap-1 @max-[48rem]:space-y-0 @max-[48rem]:py-1.5">
        <div className="flex items-center justify-between gap-2 @max-[48rem]:col-start-2 @max-[48rem]:row-start-1">
          <h2 className="truncate text-sm font-medium @max-[48rem]:sr-only">
            {t('cloneFlow.choose_voice')}
          </h2>
          <Link
            to="/gallery"
            title={t('voiceSelector.openGallery')}
            aria-label={t('voiceSelector.openGallery')}
            className={buttonVariants({ variant: 'ghost', size: 'icon-sm' })}
          >
            <LibraryIcon />
          </Link>
        </div>
        <div
          role="group"
          aria-label={t('cloneFlow.choose_voice')}
          className="grid min-w-0 grid-cols-3 gap-0.5 @max-[48rem]:col-start-1 @max-[48rem]:row-start-1 rounded-lg bg-muted/60 p-0.5"
        >
          {VIEWS.map(([value, label, Icon]) => (
            <Button
              key={value}
              size="xs"
              variant="ghost"
              className="min-w-0 text-muted-foreground aria-pressed:bg-background aria-pressed:text-foreground aria-pressed:shadow-sm"
              aria-pressed={view === value}
              onClick={() => setView(value)}
            >
              <Icon aria-hidden="true" />
              <span className="truncate">{t(label)}</span>
            </Button>
          ))}
        </div>
        <div className="col-span-full flex items-center gap-1">
          <div className="min-w-0 flex-1">
            <WorkspaceSearch value={search} onChange={setSearch} />
          </div>
          <VoiceFilters facets={facets} onChange={setFacets} />
        </div>
        {Boolean(categories.data?.length) && (
          <div
            role="group"
            aria-label={t('gallery.filters')}
            className="studio-scrollbar col-span-full flex gap-1 overflow-x-auto pb-1 [mask-image:linear-gradient(to_right,black_94%,transparent)] rtl:[mask-image:linear-gradient(to_left,black_94%,transparent)]"
          >
            {[{ id: '', name: t('gallery.all') }, ...(categories.data ?? [])].map((item) => (
              <Button
                key={item.id}
                size="xs"
                variant={category === item.id ? 'secondary' : 'ghost'}
                className="shrink-0"
                aria-pressed={category === item.id}
                onClick={() => setCategory(item.id)}
              >
                {item.name}
              </Button>
            ))}
          </div>
        )}
        {Object.keys(facets).length > 0 && (
          <div className="col-span-full">
            <ActiveVoiceFilters facets={facets} onChange={setFacets} />
          </div>
        )}
        {filtered && settled && (
          <p
            role="status"
            className="col-span-full px-1 text-xs text-muted-foreground tabular-nums"
          >
            {t('gallery.search_results', { count: total })}
          </p>
        )}
      </div>
      <div
        ref={scrollRef}
        className="studio-scrollbar min-h-0 flex-1 overflow-y-auto px-2 pb-3"
        aria-busy={source.isFetching}
      >
        {source.error && (
          <PipelineFailure
            fallback={describeError(source.error)}
            action={
              <Button
                size="xs"
                variant="ghost"
                onClick={() =>
                  void (view === 'recent'
                    ? recent.retry()
                    : view === 'favorites'
                      ? starred.refetch()
                      : catalogue.isFetchNextPageError
                        ? catalogue.fetchNextPage()
                        : catalogue.refetch())
                }
              >
                {t('common.retry')}
              </Button>
            }
          />
        )}
        {source.isPending && (
          <div role="status" aria-label={t('common.loading')} className="space-y-2 px-1">
            {[0, 1, 2, 3, 4].map((row) => (
              <Skeleton key={row} className="h-14 rounded-xl" />
            ))}
          </div>
        )}
        {settled && !voices.length && (
          <LibraryEmptyState
            icon={view === 'favorites' ? StarIcon : view === 'recent' ? HistoryIcon : SearchIcon}
            title={t(
              view === 'favorites' && !favorites.length
                ? 'gallery.empty_favorites'
                : filtered
                  ? 'gallery.no_matches'
                  : 'common.empty',
            )}
          >
            {filtered && (
              <Button size="sm" variant="outline" onClick={reset}>
                {t('gallery.reset')}
              </Button>
            )}
          </LibraryEmptyState>
        )}
        <VirtualGrid
          aria-label={t('gallery.zone_archetypes')}
          items={voices}
          scrollRef={scrollRef}
          getKey={(voice) => voice.id}
          pinnedKeys={pinnedKeys}
          columnCount={1}
          threshold={20}
          estimateRowSize={72}
          gap={4}
          renderCard={(voice) => {
            const selected = voice.id === selectedId;
            return (
              <div
                className={cn(
                  'relative flex items-center gap-3 rounded-xl px-2.5 py-2 transition-colors',
                  selected ? 'bg-accent text-accent-foreground' : 'hover:bg-accent/50',
                )}
              >
                <span className="relative shrink-0">
                  <VoiceAvatar id={voice.id} gender={voice.facets.gender} />
                  {selected && (
                    <span className="absolute -end-0.5 -bottom-0.5 grid size-4 place-items-center rounded-full bg-primary text-primary-foreground ring-2 ring-background">
                      <CheckIcon aria-hidden="true" className="size-2.5" strokeWidth={3} />
                    </span>
                  )}
                </span>
                <div className="min-w-0 flex-1">
                  {/* Stretched over the row, so all of it selects except its own controls. */}
                  <button
                    type="button"
                    aria-pressed={selected}
                    disabled={disabled}
                    className="block max-w-full rounded text-start wrap-anywhere text-sm font-medium outline-none after:absolute after:inset-0 after:rounded-xl focus-visible:after:ring-2 focus-visible:after:ring-ring focus-visible:after:ring-inset"
                    onClick={() => onSelect(voice)}
                  >
                    {voice.name}
                  </button>
                  <VoiceDetails voice={voice} className="mt-0.5" />
                </div>
                <div className="relative z-10 flex shrink-0 items-center gap-0.5">
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    title={t('gallery.favorite')}
                    aria-label={t('gallery.favorite') + ': ' + voice.name}
                    aria-pressed={favorites.includes(voice.id)}
                    onClick={() => toggle(voice.id)}
                  >
                    <StarIcon
                      className={
                        favorites.includes(voice.id)
                          ? 'fill-primary text-primary'
                          : 'text-muted-foreground'
                      }
                    />
                  </Button>
                  <VoicePreview
                    path={galleryPreviewPath(voice.id)}
                    fallbackPath={galleryPreviewPath(voice.id) + '?local=true'}
                    source={'speech-' + voice.id}
                    onInteract={() => setPending(voice.id)}
                    onPlaying={() => setPlaying(voice.id)}
                  />
                </div>
              </div>
            );
          }}
        />
        {view === 'all' && <GalleryPageEnd scrollRef={scrollRef} query={catalogue} />}
      </div>
    </aside>
  );
}
