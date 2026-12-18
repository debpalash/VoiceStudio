import { LibraryEmptyState } from '@/components/library-empty-state';
import {
  AudioLinesIcon,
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
  UsersIcon,
  FolderInputIcon,
  TagIcon,
  type LucideIcon,
} from 'lucide-react';
import { focusSidebarControl, SecondarySidebar } from '@/components/workspace-sidebar';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { PipelineFailure } from '@/components/pipeline-failure';
import { CommunityView } from './community-view';
import { VoiceDestinations } from './voice-destinations';
import { placeLongformVoice } from './place-voice';
import type { Mode } from '@/features/longform/longform-session';
import { ImportsView } from './imports-view';
import { FACETS } from '@shared/components/gallery/facets';
import { FAVORITES_KEY, readFavorites, favoriteCatalogue } from './favorites';
import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from '@tanstack/react-router';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { LoaderCircleIcon, StarIcon } from 'lucide-react';
import { Button, buttonVariants } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { AudioPreviewButton } from '@/components/audio-preview-button';
import { VoiceAvatar } from '@/components/voice-avatar';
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
  const [zone, setZone] = useState<'archetypes' | 'imports' | 'community'>('archetypes');
  const searchInput = useRef<HTMLInputElement>(null);
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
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
  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), 200);
    return () => clearTimeout(timer);
  }, [search]);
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
    setQuery('');
    setFavoritesOnly(false);
    focusSidebarControl(searchInput.current);
  };
  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        <h1 className="text-sm font-medium">{t('nav.gallery')}</h1>
      </WorkspaceHeader>
      <div className="flex shrink-0 flex-wrap items-center gap-2 px-4 pb-2">
        <div
          role="group"
          aria-label={t('nav.gallery')}
          className="flex min-w-0 flex-wrap items-center gap-1"
        >
          {(['archetypes', 'community', 'imports'] as const).map((value) => (
            <Button
              key={value}
              size="sm"
              variant={zone === value ? 'secondary' : 'ghost'}
              className="h-auto min-h-9 max-w-full whitespace-normal rounded-lg px-3 text-muted-foreground aria-pressed:bg-primary/12 aria-pressed:text-primary"
              aria-pressed={zone === value}
              disabled={saving !== null}
              onClick={() => setZone(value)}
            >
              {value === 'archetypes' ? (
                <AudioLinesIcon />
              ) : value === 'community' ? (
                <UsersIcon />
              ) : (
                <FolderInputIcon />
              )}
              {t('gallery.zone_' + value)}
            </Button>
          ))}
        </div>
      </div>
      {zone === 'community' ? (
        <CommunityView favorites={favorites} toggleFavorite={toggleFavorite} />
      ) : zone === 'imports' ? (
        <ImportsView />
      ) : (
        <div className="flex min-h-0 flex-1 @max-[40rem]:flex-col">
          <SecondarySidebar
            title={t('gallery.filters')}
            icon={ListFilterIcon}
            variant="navigation"
            size="compact"
            className="space-y-0.5"
          >
            <div className="relative mb-2">
              <SearchIcon
                aria-hidden="true"
                className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground"
              />
              <Input
                type="search"
                className="h-9 pl-8"
                ref={searchInput}
                aria-label={t('common.search')}
                placeholder={t('common.search')}
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </div>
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
            <Button
              className="min-h-8 h-auto w-full justify-start gap-2 rounded-lg px-2 py-1.5 text-start whitespace-normal font-normal [&_svg]:text-muted-foreground"
              variant={favoritesOnly ? 'secondary' : 'ghost'}
              aria-pressed={favoritesOnly}
              onClick={() => setFavoritesOnly((value) => !value)}
            >
              <StarIcon />
              {t('gallery.favorites')}
            </Button>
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
          </SecondarySidebar>
          <section className="studio-scrollbar min-w-0 flex-1 overflow-y-auto px-4 pt-2 pb-5 lg:px-5">
            <div className="mx-auto max-w-6xl space-y-3">
              <div className="flex min-h-8 flex-wrap items-center gap-2">
                <h2 className="text-base font-semibold tracking-tight">
                  {favoritesOnly
                    ? t('gallery.favorites')
                    : (categories.data?.find((item) => item.id === category)?.name ??
                      t('gallery.all'))}
                </h2>
                {!loading && !requestError && (
                  <span
                    className="rounded-md bg-muted/60 px-2 py-1 text-xs text-muted-foreground tabular-nums"
                    role="status"
                  >
                    {(favoritesOnly
                      ? items.length
                      : (catalogue.data?.pages[0]?.total ?? items.length)
                    ).toLocaleString(i18n.language)}
                  </span>
                )}
                {(filtered || favoritesOnly || search) && (
                  <Button className="ms-auto" size="sm" variant="ghost" onClick={resetFilters}>
                    <RotateCcwIcon />
                    {t('gallery.reset')}
                  </Button>
                )}
              </div>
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
                    <Link
                      to="/design"
                      className={buttonVariants({ variant: 'outline', size: 'sm' })}
                    >
                      {t('nav.design')}
                    </Link>
                  )}
                </LibraryEmptyState>
              )}
              <div className="grid grid-cols-[repeat(auto-fill,minmax(min(246px,100%),1fr))] gap-3">
                {!cardsReady &&
                  items
                    .slice(0, 6)
                    .map((item) => <Skeleton key={item.id} aria-hidden="true" className="h-40" />)}
                {cardsReady &&
                  items.map((item) => (
                    <article
                      key={item.id}
                      className="flex min-w-0 flex-col gap-3 studio-panel p-4 transition-colors hover:border-primary/30 focus-within:border-primary/50"
                    >
                      <div className="flex items-center gap-2">
                        <VoiceAvatar id={item.id} name={item.name} />
                        <h2
                          className="min-w-0 flex-1 text-sm leading-5 font-semibold wrap-anywhere"
                          title={item.name}
                        >
                          {item.name}
                        </h2>
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          aria-label={t('gallery.favorite') + ': ' + item.name}
                          aria-pressed={favorites.includes(item.id)}
                          onClick={() => toggleFavorite(item.id)}
                        >
                          <StarIcon
                            className={
                              favorites.includes(item.id) ? 'fill-primary text-primary' : ''
                            }
                          />
                        </Button>
                      </div>
                      <div className="flex flex-1 flex-wrap content-start gap-1.5">
                        {item.instruct.split(',').map((part, index) => (
                          <span
                            key={index}
                            className="rounded-md bg-foreground/5 px-2 py-1 text-xs wrap-anywhere text-muted-foreground first-letter:uppercase"
                          >
                            {part.trim()}
                          </span>
                        ))}
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <AudioPreviewButton
                          src={apiPath('/archetypes/' + encodeURIComponent(item.id) + '/preview')}
                          fallbackSrc={apiPath(
                            '/archetypes/' + encodeURIComponent(item.id) + '/preview?local=true',
                          )}
                          source={'gallery-' + item.id}
                        />
                        <Button
                          size="sm"
                          variant="secondary"
                          className="ms-auto bg-primary/10 text-primary hover:bg-primary/20"
                          disabled={Boolean(saving)}
                          onClick={() => void useVoice(item.id)}
                        >
                          {saving === item.id && <LoaderCircleIcon className="animate-spin" />}
                          {t(saving === item.id ? 'gallery.saving' : 'gallery.use_voice')}
                        </Button>
                        <VoiceDestinations
                          disabled={Boolean(saving)}
                          onChoose={(target) => void useVoice(item.id, target)}
                        />
                      </div>
                    </article>
                  ))}
              </div>
              {!favoritesOnly && catalogue.hasNextPage && (
                <Button
                  variant="outline"
                  disabled={catalogue.isFetchingNextPage}
                  onClick={() => void catalogue.fetchNextPage()}
                >
                  {t('gallery.load_more')}
                </Button>
              )}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
