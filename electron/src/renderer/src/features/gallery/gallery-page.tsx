import { useGalleryPreviews, UseVoiceButton, GalleryPageEnd } from './gallery-grid';
import { VirtualGrid } from '@/components/virtual-list';
import { VoiceTraits } from './voice-traits';
import { LibraryEmptyState } from '@/components/library-empty-state';
import {
  AudioLinesIcon,
  UsersIcon,
  FolderInputIcon,
  ChevronRightIcon,
  Grid2X2Icon,
  ListFilterIcon,
  RotateCcwIcon,
  SearchIcon,
  BookOpenIcon,
  MessagesSquareIcon,
  DramaIcon,
  SmartphoneIcon,
  TvIcon,
  MegaphoneIcon,
  GraduationCapIcon,
  TagIcon,
  type LucideIcon,
} from 'lucide-react';
import { Popover } from '@base-ui/react/popover';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { PipelineFailure } from '@/components/pipeline-failure';
import { CommunityView } from './community-view';
import { VoiceDestinations } from './voice-destinations';
import { placeLongformVoice } from './place-voice';
import type { Mode } from '@/features/longform/longform-session';
import { ImportsView } from './imports-view';
import { FACETS } from '@shared/components/gallery/facets';
import { FAVORITES_KEY, readFavorites, favoriteCatalogue } from './favorites';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useNavigate } from '@tanstack/react-router';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { StarIcon } from 'lucide-react';
import { Button, buttonVariants } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { AudioPreviewButton } from '@/components/audio-preview-button';
import { VoiceCover, voiceCard } from './voice-cover';
import { apiJson, apiPath, describeError } from '@/lib/api/client';
import { queryKeys } from '@/lib/query';
import type { Profile } from '@/lib/api/types';
import type { ArchetypePage, ArchetypeCategory } from '@shared/api/archetypes-types';
import { mergeDescribedAttrs } from '@shared/utils/voiceInstruct';
import { STORAGE, readDraft } from '@/features/design/design-draft';
import { setCloneSetting } from '@/lib/store/clone-settings';
import { onStorageKey } from '@/lib/storage-events';
import { useAfterPaint } from '@/hooks/use-after-paint';
import { Skeleton } from '@/components/ui/skeleton';

const categoryIcons: Record<string, LucideIcon> = {
  narration: BookOpenIcon,
  conversational: MessagesSquareIcon,
  characters: DramaIcon,
  social: SmartphoneIcon,
  entertainment: TvIcon,
  advertisement: MegaphoneIcon,
  informative: GraduationCapIcon,
};

const FACET_LABELS: Record<string, string> = {
  gender: 'clone.cat_Gender',
  age: 'clone.cat_Age',
  pitch: 'clone.cat_Pitch',
  accent: 'clone.cat_AccentDialect',
  lang: 'clone.language',
};

export function GalleryPage() {
  const { t, i18n } = useTranslation();
  // Dozens of voice cards; the filters and header paint first.
  const cardsReady = useAfterPaint();
  const navigate = useNavigate();
  const client = useQueryClient();
  const scrollRef = useRef<HTMLElement>(null);
  const { pinnedKeys, setPending, setPlaying } = useGalleryPreviews();
  const [communityTools, setCommunityTools] = useState<HTMLDivElement | null>(null);
  const [zone, setZone] = useState<'archetypes' | 'imports' | 'community'>('archetypes');
  const searchInput = useRef<HTMLInputElement>(null);
  const [search, setSearch] = useState('');
  const query = search.trim();
  const [category, setCategory] = useState('');
  const [facets, setFacets] = useState<Record<string, string>>({});
  const [favorites, setFavorites] = useState(readFavorites);
  // Favorites pulled by Cloud sync replace the list, so a later toggle never writes the old one back.
  useEffect(() => onStorageKey(FAVORITES_KEY, () => setFavorites(readFavorites())), []);
  const [favoritesOnly, setFavoritesOnly] = useState(false);
  const toggleFavorite = (id: string) =>
    setFavorites((current) => {
      const next = current.includes(id)
        ? current.filter((value) => value !== id)
        : [...current, id];
      try {
        localStorage.setItem(FAVORITES_KEY, JSON.stringify(next));
      } catch {
        /* In-memory fallback. */
      }
      return next;
    });
  const facet = (key: string, value: string) =>
    setFacets((current) => {
      const next = { ...current };
      if (next[key] === value) delete next[key];
      else next[key] = value;
      return next;
    });
  const [saving, setSaving] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const operation = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [query, category, facets, favoritesOnly]);
  useEffect(() => () => operation.current?.abort(), []);
  const categories = useQuery({
    queryKey: ['archetype-categories'],
    queryFn: ({ signal }) => apiJson<ArchetypeCategory[]>('/archetypes/categories', { signal }),
    staleTime: 300000,
  });
  const catalogue = useInfiniteQuery({
    queryKey: ['archetypes', query, category, facets],
    enabled: zone === 'archetypes' && !favoritesOnly,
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
    staleTime: 300000,
  });
  const favoriteResults = useQuery({
    queryKey: ['archetypes-favorites', query, category, facets],
    queryFn: ({ signal }) => favoriteCatalogue({ ...facets, q: query, use_case: category }, signal),
    enabled: zone === 'archetypes' && favoritesOnly && favorites.length > 0,
    staleTime: 300000,
  });
  const useVoice = async (id: string, target?: Mode) => {
    if (operation.current) return;
    const active = new AbortController();
    operation.current = active;
    setSaving(id);
    setError(null);
    try {
      const result = await apiJson<{ profile_id: string }>(
        '/archetypes/' + encodeURIComponent(id) + '/use',
        { method: 'POST', signal: active.signal },
      );
      const profiles = await apiJson<Profile[]>('/profiles', {
        signal: active.signal,
      });
      client.setQueryData(queryKeys.profiles, profiles);
      if (active.signal.aborted) return;
      const profile = profiles.find((item) => item.id === result.profile_id);
      if (!profile) throw new Error('Saved profile missing');
      if (target) {
        placeLongformVoice(profile, target);
        await navigate({
          to: target === 'stories' ? '/stories' : '/audiobook',
        });
        return;
      }
      let attrs = {};
      try {
        attrs = JSON.parse(profile.vd_states || '{}');
      } catch {
        /* Legacy attributes use defaults. */
      }
      const draft = readDraft();
      localStorage.setItem(
        STORAGE,
        JSON.stringify({
          ...draft,
          attrs: mergeDescribedAttrs(attrs),
          seed: profile.seed ?? draft.seed,
        }),
      );
      setCloneSetting('language', profile.language || 'Auto');
      await navigate({ to: '/design' });
    } catch (cause) {
      if (!active.signal.aborted)
        setError(t('gallery.use_failed', { message: describeError(cause) }));
    } finally {
      if (!active.signal.aborted) setSaving(null);
      operation.current = null;
    }
  };
  const items = favoritesOnly
    ? (favoriteResults.data || []).filter((item) => favorites.includes(item.id))
    : catalogue.data?.pages.flatMap((page) => page.items) || [];
  const loading = favoritesOnly
    ? favorites.length > 0 && favoriteResults.isPending
    : catalogue.isPending;
  const requestError =
    (favoritesOnly ? favoriteResults.error : catalogue.error) || categories.error;
  const filtered = Boolean(query || category || Object.keys(facets).length);
  const resetFilters = () => {
    setFacets({});
    setCategory('');
    setSearch('');
    setFavoritesOnly(false);
    searchInput.current?.focus();
  };
  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        <h1 className="text-sm font-medium">{t('nav.gallery')}</h1>
      </WorkspaceHeader>
      <div className="mx-auto flex w-full max-w-7xl shrink-0 flex-wrap items-center justify-between gap-3 px-5 py-4">
        <div
          role="group"
          aria-label={t('nav.gallery')}
          className="flex min-w-0 flex-wrap items-center gap-1"
        >
          {(['archetypes', 'community', 'imports'] as const).map((value) => (
            <Button
              key={value}
              size="sm"
              variant="ghost"
              className="h-auto min-h-9 max-w-full whitespace-normal rounded-lg px-2 text-muted-foreground hover:bg-accent/40 aria-pressed:bg-transparent aria-pressed:text-foreground relative after:absolute after:inset-x-2 after:bottom-0 after:h-0.5 after:rounded-full aria-pressed:after:bg-primary aria-pressed:[&_svg]:text-primary"
              aria-pressed={zone === value}
              disabled={saving !== null}
              onClick={() => setZone(value)}
            >
              {value === 'archetypes' ? (
                <AudioLinesIcon aria-hidden="true" />
              ) : value === 'community' ? (
                <UsersIcon aria-hidden="true" />
              ) : (
                <FolderInputIcon aria-hidden="true" />
              )}
              {t('gallery.zone_' + value)}
            </Button>
          ))}
        </div>

        {zone === 'community' && (
          <div ref={setCommunityTools} className="min-w-0 flex-1 basis-80 max-w-md" />
        )}
        {zone === 'archetypes' && (
          <div className="flex min-w-0 flex-1 basis-80 items-center gap-1 sm:max-w-md">
            <div className="relative min-w-0 flex-1">
              <SearchIcon
                aria-hidden="true"
                className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground"
              />
              <Input
                type="search"
                className="h-9 rounded-xl pl-8 placeholder:truncate pe-16"
                ref={searchInput}
                aria-label={t('common.search')}
                placeholder={t('common.search')}
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
              {!loading && !requestError && (
                <span
                  className="pointer-events-none absolute end-3 top-1/2 -translate-y-1/2 text-xs text-muted-foreground tabular-nums"
                  role="status"
                >
                  {(favoritesOnly
                    ? items.length
                    : (catalogue.data?.pages[0]?.total ?? items.length)
                  ).toLocaleString(i18n.language)}
                </span>
              )}
            </div>

            <Button
              size="icon"
              variant="ghost"
              title={t('gallery.favorites')}
              aria-label={t('gallery.favorites')}
              aria-pressed={favoritesOnly}
              onClick={() => setFavoritesOnly((value) => !value)}
            >
              <StarIcon className={favoritesOnly ? 'fill-primary text-primary' : ''} />
            </Button>
            <Popover.Root>
              <Popover.Trigger
                aria-label={t('gallery.filters')}
                title={t('gallery.filters')}
                className="flex h-9 max-w-[45%] items-center gap-1.5 rounded-lg px-2 text-sm hover:bg-accent data-popup-open:bg-accent"
              >
                <ListFilterIcon className="size-4 shrink-0" />
                <span className="truncate">{t('gallery.filters')}</span>
                {(category || Object.keys(facets).length > 0) && (
                  <span className="rounded-full bg-primary px-1.5 text-xs text-primary-foreground">
                    {Number(Boolean(category)) + Object.keys(facets).length}
                  </span>
                )}
              </Popover.Trigger>
              <Popover.Portal>
                <Popover.Positioner
                  align="end"
                  sideOffset={8}
                  collisionPadding={12}
                  className="z-50"
                >
                  <Popover.Popup
                    aria-label={t('gallery.filters')}
                    className="studio-scrollbar max-h-[min(75dvh,var(--available-height))] w-[min(24rem,calc(100vw-24px))] overflow-y-auto rounded-2xl border bg-popover p-3 text-popover-foreground shadow-xl"
                  >
                    <div className="mb-2 flex flex-col gap-0.5 border-b pb-2">
                      <Button
                        className="min-h-8 h-auto w-full justify-start gap-2 rounded-lg px-2 py-1.5 text-start whitespace-normal font-normal [&_svg]:text-muted-foreground"
                        variant={!category ? 'secondary' : 'ghost'}
                        aria-pressed={!category}
                        onClick={() => setCategory('')}
                      >
                        <Grid2X2Icon />
                        {t('gallery.all')}
                      </Button>
                      {categories.data?.map((item) => {
                        const Icon = categoryIcons[item.id] ?? TagIcon;
                        return (
                          <Button
                            key={item.id}
                            className="min-h-8 h-auto w-full justify-start gap-2 rounded-lg px-2 py-1.5 text-start whitespace-normal font-normal [&_svg]:text-muted-foreground"
                            variant={category === item.id ? 'secondary' : 'ghost'}
                            aria-pressed={category === item.id}
                            onClick={() => setCategory(item.id)}
                          >
                            <Icon />
                            {item.name}
                          </Button>
                        );
                      })}
                    </div>{' '}
                    {Object.entries(FACETS).map(([key, values]) => (
                      <details
                        key={key}
                        className="group rounded-lg px-2 py-2 text-[13px] hover:bg-accent/30 open:bg-background/40"
                      >
                        <summary className="flex cursor-pointer list-none items-center gap-1.5 font-medium">
                          <ChevronRightIcon className="order-last ms-auto size-3.5 text-muted-foreground transition-transform group-open:rotate-90" />
                          {t(FACET_LABELS[key])}
                          {facets[key] && (
                            <span className="truncate text-xs text-primary">{facets[key]}</span>
                          )}
                        </summary>
                        <div className="mt-2 flex flex-wrap gap-1">
                          {values.map((value) => (
                            <Button
                              key={value}
                              size="xs"
                              variant={facets[key] === value ? 'secondary' : 'ghost'}
                              aria-pressed={facets[key] === value}
                              onClick={() => facet(key, value)}
                            >
                              {value}
                            </Button>
                          ))}
                        </div>
                      </details>
                    ))}
                    <Button
                      className="min-h-8 h-auto w-full justify-start gap-2 rounded-lg px-2 py-1.5 text-start whitespace-normal font-normal [&_svg]:text-muted-foreground"
                      variant="ghost"
                      aria-pressed={facets.whisper === 'true'}
                      onClick={() => facet('whisper', 'true')}
                    >
                      <AudioLinesIcon />
                      {t('clone.opt_whisper')}
                    </Button>
                  </Popover.Popup>
                </Popover.Positioner>
              </Popover.Portal>
            </Popover.Root>
            {(filtered || favoritesOnly || search) && (
              <Button
                size="icon-sm"
                variant="ghost"
                title={t('gallery.reset')}
                aria-label={t('gallery.reset')}
                onClick={resetFilters}
              >
                <RotateCcwIcon />
              </Button>
            )}
          </div>
        )}
      </div>
      {zone === 'community' ? (
        <CommunityView
          toolbar={communityTools}
          favorites={favorites}
          toggleFavorite={toggleFavorite}
        />
      ) : zone === 'imports' ? (
        <ImportsView />
      ) : (
        <section
          ref={scrollRef}
          className="studio-scrollbar min-h-0 min-w-0 flex-1 overflow-y-auto"
        >
          <div className="mx-auto max-w-7xl space-y-3 px-5 pt-1 pb-6">
            {(error || requestError) && (
              <PipelineFailure
                fallback={error || describeError(requestError)}
                action={
                  requestError ? (
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() => {
                        void categories.refetch();
                        if (favoritesOnly) void favoriteResults.refetch();
                        else if (catalogue.isFetchNextPageError) void catalogue.fetchNextPage();
                        else void catalogue.refetch();
                      }}
                    >
                      {t('common.retry')}
                    </Button>
                  ) : undefined
                }
                onDismiss={error ? () => setError(null) : undefined}
              />
            )}
            {loading && <p role="status">{t('common.loading')}</p>}
            {!loading && !requestError && !error && !items.length && (
              <LibraryEmptyState
                icon={favoritesOnly ? StarIcon : filtered ? SearchIcon : AudioLinesIcon}
                title={t(
                  favoritesOnly && !favorites.length
                    ? 'gallery.empty_favorites'
                    : filtered || favoritesOnly
                      ? 'gallery.no_matches'
                      : 'common.empty',
                )}
              >
                {filtered || favoritesOnly ? (
                  <Button size="sm" variant="outline" onClick={resetFilters}>
                    {t(filtered ? 'gallery.reset' : 'gallery.zone_archetypes')}
                  </Button>
                ) : (
                  <Link to="/design" className={buttonVariants({ variant: 'outline', size: 'sm' })}>
                    {t('nav.design')}
                  </Link>
                )}
              </LibraryEmptyState>
            )}
            {!cardsReady ? (
              <Skeleton className="h-40" />
            ) : (
              <VirtualGrid
                aria-label={t('gallery.zone_archetypes')}
                items={items}
                scrollRef={scrollRef}
                getKey={(item) => item.id}
                pinnedKeys={pinnedKeys}
                threshold={12}
                minCardWidth={268}
                gap={16}
                renderCard={(item) => (
                  <article key={item.id} className={voiceCard + ' h-full'}>
                    <VoiceCover id={item.id}>
                      {' '}
                      <AudioPreviewButton
                        onInteract={() => setPending(item.id)}
                        onPlaying={() => setPlaying(item.id)}
                        src={apiPath('/archetypes/' + encodeURIComponent(item.id) + '/preview')}
                        fallbackSrc={apiPath(
                          '/archetypes/' + encodeURIComponent(item.id) + '/preview?local=true',
                        )}
                        source={'gallery-' + item.id}
                      />
                      <Button
                        variant="ghost"
                        size="icon-xs"
                        aria-label={t('gallery.favorite') + ': ' + item.name}
                        aria-pressed={favorites.includes(item.id)}
                        onClick={() => toggleFavorite(item.id)}
                      >
                        <StarIcon
                          className={favorites.includes(item.id) ? 'fill-primary text-primary' : ''}
                        />
                      </Button>
                    </VoiceCover>
                    <div className="flex flex-1 flex-col px-4 pb-3 pt-2">
                      <h2 className="text-base font-semibold tracking-tight wrap-anywhere">
                        {item.name}
                      </h2>
                      <VoiceTraits item={item} />
                      <div className="mt-auto flex items-center justify-between gap-2 pt-3">
                        <UseVoiceButton
                          saving={saving === item.id}
                          disabled={Boolean(saving)}
                          onClick={() => void useVoice(item.id)}
                        />
                        <VoiceDestinations
                          disabled={Boolean(saving)}
                          onChoose={(target) => void useVoice(item.id, target)}
                        />
                      </div>
                    </div>
                  </article>
                )}
              />
            )}
            {cardsReady && !favoritesOnly && (
              <GalleryPageEnd scrollRef={scrollRef} query={catalogue} />
            )}
          </div>
        </section>
      )}
    </div>
  );
}
