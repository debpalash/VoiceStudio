import { createPortal } from 'react-dom';
import { Menu } from '@base-ui/react/menu';
import { Popover } from '@base-ui/react/popover';
import { buttonVariants } from '@/components/ui/button';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { ModelLicenseIcon } from '@/features/settings/model-license-icon';
import {
  modelLicenseCategory,
  modelLicenseCategoryKey,
} from '@/features/settings/model-license-contract';
import { VoiceTraits } from './voice-traits';
import { useGalleryPreviews, UseVoiceButton, GalleryPageEnd } from './gallery-grid';
import { VoiceCover, voiceCard } from './voice-cover';
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from 'react';
import { keepPreviousData, useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import {
  BadgeCheckIcon,
  ListFilterIcon,
  RotateCcwIcon,
  PlusIcon,
  SearchIcon,
  SendIcon,
  StarIcon,
  MicIcon,
} from 'lucide-react';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { runRendererTask } from '@/lib/global-error-recovery';
import { AudioPreviewButton } from '@/components/audio-preview-button';
import { VirtualGrid } from '@/components/virtual-list';
import { PipelineFailure } from '@/components/pipeline-failure';
import { apiJson, apiPath, describeError } from '@/lib/api/client';
import { queryKeys } from '@/lib/query';
import { patchCloneSettings } from '@/lib/store/clone-settings';
import { selectCloneProfile } from '@/lib/store/reference';
import { getBridge } from '@/components/bridge';
import { STORAGE, readDraft } from '@/features/design/design-draft';
import { instructToVdStates, mergeDescribedAttrs } from '@shared/utils/voiceInstruct';
import type { CommunityItem, CommunityPage } from '@shared/api/community-types';
import type { Profile } from '@/lib/api/types';
import type { Mode } from '@/features/longform/longform-session';
import { placeLongformVoice } from './place-voice';
import { VoiceDestinations } from './voice-destinations';
export const communityKey = (item: CommunityItem) =>
  'community:' + (item._source_repo || item.source || 'default') + ':' + item.id;

const ALL = '*';
/**
 * One card per voice: the same voice can arrive from two catalogue sources or
 * across overlapping pages, and listing it twice reads as two different voices.
 */
export function uniqueCommunityItems(items: readonly CommunityItem[]): CommunityItem[] {
  const seen = new Set<string>();
  return items.filter((item) => {
    const keys = [
      communityKey(item),
      `${item.type}:${item.name.trim().toLocaleLowerCase()}:${(item.instruct || item.audio?.ref_text || '').trim()}`,
    ];
    if (keys.some((key) => seen.has(key))) return false;
    for (const key of keys) seen.add(key);
    return true;
  });
}

/** The same search the Archetypes list offers: name, description, author or language. */
export function matchesCommunitySearch(item: CommunityItem, query: string): boolean {
  const needle = query.trim().toLocaleLowerCase();
  if (!needle) return true;
  return [item.name, item.instruct, item.audio?.ref_text, item.author, item.language]
    .filter((value): value is string => typeof value === 'string')
    .some((value) => value.toLocaleLowerCase().includes(needle));
}
const NEW_FOR_MS = 30 * 24 * 60 * 60 * 1000;
const GITHUB_HANDLE = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$/;

/** Joined the gallery in the last 30 days (``added_at`` is a validated ISO date). */
export function isNewItem(item: CommunityItem, now = Date.now()): boolean {
  if (typeof item.added_at !== 'string') return false;
  const added = Date.parse(item.added_at + 'T00:00:00Z');
  return Number.isFinite(added) && added <= now && now - added < NEW_FOR_MS;
}

/** Profile URL for a community author who credited themselves by GitHub handle. */
export function authorProfileUrl(author?: unknown): string | null {
  // Remote data: an older backend may still pass a non-string through.
  if (typeof author !== 'string' || !GITHUB_HANDLE.test(author)) return null;
  if (author.toLowerCase() === 'voicestudio') return null;
  return 'https://github.com/' + author;
}

function openAuthor(event: MouseEvent<HTMLAnchorElement>) {
  const bridge = getBridge();
  if (!bridge) return;
  event.preventDefault();
  const href = event.currentTarget.href;
  runRendererTask('Open gallery author profile', () => bridge.files.openExternal(href));
}
export function CommunityView({
  toolbar,
  favorites,
  toggleFavorite,
}: {
  toolbar?: HTMLDivElement | null;
  favorites: string[];
  toggleFavorite(id: string): void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const navigate = useNavigate();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLElement>(null);
  const { pinnedKeys, setPending, setPlaying } = useGalleryPreviews();

  const active = useRef(false);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const [pack, setPack] = useState(ALL);
  const [language, setLanguage] = useState(ALL);
  const [search, setSearch] = useState('');
  const query = search.trim();
  useLayoutEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [query, pack, language]);
  const catalogue = useInfiniteQuery({
    queryKey: ['community-gallery', pack, language, query],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => {
      const params = new URLSearchParams({ offset: String(pageParam), limit: '100' });
      if (query) params.set('q', query);
      if (pack !== ALL) params.set('pack', pack);
      if (language !== ALL) params.set('lang', language);
      return apiJson<CommunityPage>('/community/items?' + params, { signal });
    },
    getNextPageParam: (page) =>
      page.items.length && page.offset + page.items.length < page.total
        ? page.offset + page.items.length
        : undefined,
    placeholderData: keepPreviousData,
    staleTime: 300000,
  });
  const facets = catalogue.data?.pages[0];
  const packs = facets?.packs || [];
  const languages = facets?.languages || [];
  const languageItems = [
    { value: ALL, label: t('gallery.community_all_languages') },
    ...languages.map((value) => ({ value, label: value })),
  ];
  const design = async (item: CommunityItem) => {
    try {
      localStorage.setItem(
        STORAGE,
        JSON.stringify({
          ...readDraft(),
          attrs: mergeDescribedAttrs(instructToVdStates(item.instruct || '')),
        }),
      );
      patchCloneSettings({
        language: item.language || 'Auto',
        selectedProfileId: null,
      });
      await navigate({ to: '/design' });
    } catch (cause) {
      setError(describeError(cause));
    }
  };
  const use = async (item: CommunityItem, target?: Mode) => {
    if (active.current) return;
    active.current = true;
    setBusy(communityKey(item));
    setError(null);
    try {
      const result = await apiJson<{ profile_id: string }>(
        '/community/items/' +
          encodeURIComponent(item.id) +
          '/use?' +
          new URLSearchParams({ name: item.name }),
        { method: 'POST' },
      );
      const profiles = await apiJson<Profile[]>('/profiles');
      client.setQueryData(queryKeys.profiles, profiles);
      if (!mounted.current) return;
      const profile = profiles.find((value) => value.id === result.profile_id);
      if (!profile) throw new Error('Profile missing');
      if (target) {
        placeLongformVoice(profile, target);
        await navigate({
          to: target === 'stories' ? '/stories' : '/audiobook',
        });
      } else if (item.type === 'preset') {
        let attrs = instructToVdStates(item.instruct || '');
        try {
          attrs = JSON.parse(profile.vd_states || '{}');
        } catch {
          /* legacy preset */
        }
        localStorage.setItem(
          STORAGE,
          JSON.stringify({
            ...readDraft(),
            attrs: mergeDescribedAttrs(attrs),
            seed: profile.seed ?? readDraft().seed,
          }),
        );
        patchCloneSettings({
          language: profile.language || 'Auto',
          selectedProfileId: null,
        });
        await navigate({ to: '/design' });
      } else {
        selectCloneProfile(profile);
        await navigate({ to: '/clone' });
      }
    } catch (cause) {
      if (mounted.current) setError(t('gallery.use_failed', { message: describeError(cause) }));
    } finally {
      active.current = false;
      if (mounted.current) setBusy(null);
    }
  };
  const submit = async (type: 'preset' | 'voice') => {
    setError(null);
    try {
      const { url } = await apiJson<{ url: string }>('/community/submit-url?type=' + type);
      const bridge = getBridge();
      if (bridge) await bridge.files.openExternal(url);
      else window.open(url, '_blank', 'noopener,noreferrer');
    } catch (cause) {
      setError(describeError(cause));
    }
  };
  const items = useMemo(
    () =>
      uniqueCommunityItems(catalogue.data?.pages.flatMap((page) => page.items) || []).filter(
        (item) => matchesCommunitySearch(item, search),
      ),
    [catalogue.data?.pages, search],
  );
  const filterCount = Number(pack !== ALL) + Number(language !== ALL);
  const controls = (
    <div className="flex items-center gap-1">
      <div className="relative min-w-0 flex-1">
        <SearchIcon
          aria-hidden="true"
          className="pointer-events-none absolute top-1/2 start-2.5 size-4 -translate-y-1/2 text-muted-foreground"
        />
        <Input
          type="search"
          className="h-9 rounded-xl ps-8 pe-14 placeholder:truncate"
          aria-label={t('common.search')}
          placeholder={t('common.search')}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        {facets && (
          <span
            role="status"
            className="pointer-events-none absolute end-3 top-1/2 -translate-y-1/2 text-xs tabular-nums text-muted-foreground"
          >
            {(catalogue.hasNextPage ? facets.total : items.length).toLocaleString()}
          </span>
        )}
      </div>
      {(packs.length > 0 || languages.length > 1 || filterCount > 0) && (
        <Popover.Root>
          <Popover.Trigger
            aria-label={t('gallery.filters')}
            className={buttonVariants({ variant: 'ghost', size: 'sm' })}
          >
            <ListFilterIcon />
            {t('gallery.filters')}
            {filterCount > 0 && <Badge>{filterCount}</Badge>}
          </Popover.Trigger>
          <Popover.Portal>
            <Popover.Positioner sideOffset={8} align="end" collisionPadding={12} className="z-50">
              <Popover.Popup
                aria-label={t('gallery.filters')}
                className="studio-scrollbar max-h-[min(75dvh,var(--available-height))] w-[min(22rem,calc(100vw-24px))] overflow-y-auto rounded-2xl border bg-popover p-3 text-popover-foreground shadow-xl"
              >
                {packs.length > 0 && (
                  <>
                    <Popover.Title className="mb-2 px-2 text-sm font-medium">
                      {t('gallery.community_packs')}
                    </Popover.Title>
                    <ToggleGroup
                      aria-label={t('gallery.community_packs')}
                      value={[pack]}
                      onValueChange={(values) => setPack(values[0] || ALL)}
                      className="w-full flex-col items-stretch"
                    >
                      <ToggleGroupItem className="w-full justify-start" value={ALL}>
                        {t('gallery.community_all_packs')}
                      </ToggleGroupItem>
                      {packs.map((entry) => (
                        <ToggleGroupItem
                          className="w-full justify-between"
                          key={entry.id}
                          value={entry.id}
                          title={entry.description}
                        >
                          <span className="truncate">{entry.name}</span>
                          <span className="text-muted-foreground tabular-nums">{entry.count}</span>
                        </ToggleGroupItem>
                      ))}
                    </ToggleGroup>
                  </>
                )}
                {languages.length > 1 && (
                  <>
                    <h3 className="mb-2 mt-3 px-2 text-sm font-medium">
                      {t('gallery.community_language')}
                    </h3>
                    <ToggleGroup
                      aria-label={t('gallery.community_language')}
                      className="flex-wrap"
                      value={[language]}
                      onValueChange={(values) => setLanguage(values[0] || ALL)}
                    >
                      {languageItems.map(({ value, label }) => (
                        <ToggleGroupItem key={value} value={value}>
                          {label}
                        </ToggleGroupItem>
                      ))}
                    </ToggleGroup>
                  </>
                )}
                {filterCount > 0 && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="mt-2"
                    onClick={() => {
                      setPack(ALL);
                      setLanguage(ALL);
                    }}
                  >
                    <RotateCcwIcon />
                    {t('gallery.reset')}
                  </Button>
                )}
              </Popover.Popup>
            </Popover.Positioner>
          </Popover.Portal>
        </Popover.Root>
      )}
      <Menu.Root>
        <Menu.Trigger
          className={buttonVariants({ variant: 'secondary', size: 'icon-sm' })}
          title={t('gallery.submit_preset') + ' / ' + t('gallery.submit_voice')}
          aria-label={t('gallery.submit_preset') + ' / ' + t('gallery.submit_voice')}
        >
          <PlusIcon />
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Positioner sideOffset={8} align="end" className="z-50">
            <Menu.Popup className="rounded-xl border bg-popover p-1 text-popover-foreground shadow-lg outline-none">
              {(['preset', 'voice'] as const).map((type) => (
                <Menu.Item
                  key={type}
                  onClick={() => void submit(type)}
                  className="flex items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
                >
                  {type === 'preset' ? (
                    <SendIcon className="size-4" />
                  ) : (
                    <MicIcon className="size-4" />
                  )}
                  {t(type === 'preset' ? 'gallery.submit_preset' : 'gallery.submit_voice')}
                </Menu.Item>
              ))}
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
    </div>
  );
  return (
    <>
      {toolbar ? createPortal(controls, toolbar) : controls}
      <section ref={scrollRef} className="studio-scrollbar min-h-0 min-w-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-7xl space-y-3 px-5 pt-1 pb-6">
          {(error || catalogue.isError) && (
            <PipelineFailure
              fallback={error || describeError(catalogue.error)}
              action={
                catalogue.isError ? (
                  <Button
                    variant="ghost"
                    size="xs"
                    onClick={() =>
                      void (catalogue.isFetchNextPageError
                        ? catalogue.fetchNextPage()
                        : catalogue.refetch())
                    }
                  >
                    {t('common.retry')}
                  </Button>
                ) : undefined
              }
              onDismiss={error ? () => setError(null) : undefined}
            />
          )}
          {catalogue.isPending && <p role="status">{t('common.loading')}</p>}
          {!catalogue.isFetching && !catalogue.isError && !items.length && (
            <p className="rounded-2xl border border-dashed bg-card/30 px-4 py-12 text-center text-sm text-muted-foreground">
              {t(search.trim() ? 'gallery.no_matches' : 'gallery.community_empty')}
            </p>
          )}
          <VirtualGrid
            aria-label={t('gallery.zone_community')}
            items={items}
            scrollRef={scrollRef}
            getKey={communityKey}
            minCardWidth={248}
            gap={16}
            threshold={12}
            pinnedKeys={pinnedKeys}
            renderCard={(item) => (
              <article className={voiceCard + ' h-full'}>
                <VoiceCover id={communityKey(item)}>
                  <AudioPreviewButton
                    onInteract={() => setPending(communityKey(item))}
                    onPlaying={() => setPlaying(communityKey(item))}
                    src={apiPath('/community/items/' + encodeURIComponent(item.id) + '/preview')}
                    fallbackSrc={
                      item.type === 'preset'
                        ? apiPath(
                            '/community/items/' +
                              encodeURIComponent(item.id) +
                              '/preview?local=true',
                          )
                        : undefined
                    }
                    source={communityKey(item)}
                  />
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    aria-label={t('gallery.favorites') + ': ' + item.name}
                    aria-pressed={favorites.includes(communityKey(item))}
                    onClick={() => toggleFavorite(communityKey(item))}
                  >
                    <StarIcon
                      className={
                        favorites.includes(communityKey(item)) ? 'fill-primary text-primary' : ''
                      }
                    />
                  </Button>
                </VoiceCover>
                <div className="flex flex-1 flex-col gap-2 px-4 pb-3 pt-2">
                  <div className="flex items-center gap-2">
                    <h2
                      className="min-w-0 text-base font-semibold tracking-tight wrap-anywhere"
                      title={item.name}
                    >
                      {item.name}
                    </h2>
                    {isOfficial(item) && (
                      <Tooltip>
                        <TooltipTrigger
                          aria-label={t('gallery.community_official')}
                          className="shrink-0 rounded-full focus-visible:ring-2 focus-visible:ring-ring"
                        >
                          <BadgeCheckIcon
                            aria-hidden="true"
                            className="size-4 fill-sky-600 text-white dark:fill-sky-300 dark:text-card"
                          />
                        </TooltipTrigger>
                        <TooltipContent>{t('gallery.community_official')}</TooltipContent>
                      </Tooltip>
                    )}
                    {isNewItem(item) && (
                      <Badge className="ms-auto" variant="secondary">
                        {t('gallery.community_new')}
                      </Badge>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-x-2">
                    <VoiceTraits item={item} compact />
                    <LicenseBadge item={item} />
                  </div>
                  {item.audio?.ref_text && (
                    <p
                      className="line-clamp-2 text-xs leading-5 wrap-anywhere text-muted-foreground"
                      title={item.audio.ref_text}
                    >
                      {item.audio.ref_text}
                    </p>
                  )}

                  <div className="mt-auto flex items-center justify-between gap-2 pt-1">
                    <UseVoiceButton
                      saving={busy === communityKey(item)}
                      disabled={Boolean(busy)}
                      onClick={() => void use(item)}
                    />
                    <CreditLine item={item} />
                    <VoiceDestinations
                      onDesign={
                        item.type === 'preset' && item.instruct
                          ? () => void design(item)
                          : undefined
                      }
                      disabled={Boolean(busy)}
                      onChoose={(target) => void use(item, target)}
                    />
                  </div>
                </div>
              </article>
            )}
          />
          <GalleryPageEnd scrollRef={scrollRef} query={catalogue} />
        </div>
      </section>
    </>
  );
}

function isOfficial(item: CommunityItem) {
  return (
    item._source_repo?.toLowerCase() === 'debpalash/voicestudio-gallery' &&
    item.source === 'starter' &&
    item.author === 'VoiceStudio'
  );
}

function CreditLine({ item }: { item: CommunityItem }) {
  const { t } = useTranslation();
  const profile = authorProfileUrl(item.author);
  if (!item.author || isOfficial(item)) return null;
  return (
    <p className="min-w-0 flex-1 text-center text-xs text-muted-foreground wrap-anywhere">
      {profile ? (
        <a
          href={profile}
          target="_blank"
          rel="noopener noreferrer"
          onClick={openAuthor}
          aria-label={t('gallery.community_author_profile', { author: item.author })}
          className="text-primary underline-offset-2 hover:underline"
        >
          {item.author}
        </a>
      ) : (
        item.author
      )}
    </p>
  );
}

function LicenseBadge({ item }: { item: CommunityItem }) {
  const { t } = useTranslation();
  // Older servers omit the category. Match only the official catalogue's exact IDs.
  const id = item.license?.toLowerCase();
  const category = modelLicenseCategory(
    item.license_category ??
      (id === 'openrail-m' ? 'conditions' : id === 'cc-by-4.0' ? 'commercial' : 'unknown'),
  );
  const status = t(
    category === 'noncommercial'
      ? 'modelLicense.shortNoncommercial'
      : modelLicenseCategoryKey(category),
  );
  const license = item.license || t('modelLicense.shortUnknown');
  return (
    <Tooltip>
      <TooltipTrigger
        aria-label={license + ' · ' + status}
        className="inline-flex min-h-6 max-w-full items-center gap-1.5 rounded-sm text-xs text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
      >
        <ModelLicenseIcon category={category} className="size-4 shrink-0" />
        <span className="truncate">{license}</span>
      </TooltipTrigger>
      <TooltipContent className="flex-col items-start wrap-anywhere">
        <span className="font-medium">{license}</span>
        <span>{status}</span>
      </TooltipContent>
    </Tooltip>
  );
}
