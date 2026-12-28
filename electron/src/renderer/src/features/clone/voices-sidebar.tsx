import { VoiceCover, voiceCard } from '@/features/gallery/voice-cover';
import { VoiceAvatar } from '@/components/voice-avatar';
import { useNavigate, useRouterState } from '@tanstack/react-router';
import { PlayInDockButton } from '@/components/now-playing-dock';
import { SaveAudioButton } from '@/components/save-audio-button';
import { isVoiceWorkspaceTake, takePlaybackKind } from '@/lib/audio/playback-kind';
import { ProfileAvatar } from '@/components/profile-avatar';
import { setWorkspace } from '@/lib/store/workspace';
import { openTake, reuseTake, useSelectedTake } from '@/lib/store/takes';
import { useVirtualizer } from '@tanstack/react-virtual';
import {
  ArrowDownAZIcon,
  LayoutGridIcon,
  ListIcon,
  FingerprintIcon,
  PencilIcon,
  HistoryIcon,
  Redo2Icon,
  SearchIcon,
  StarIcon,
  Trash2Icon,
  WandSparklesIcon,
  UsersRoundIcon,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { LoadFailed } from '@/components/load-failed';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { formatClock } from '@/components/media-clock';
import {
  useClearHistory,
  useDeleteHistoryItem,
  useHistory,
  useToggleStarred,
} from '@/hooks/use-history';
import { useDeleteProfile, useProfiles } from '@/hooks/use-profiles';
import { audioUrl } from '@/lib/api/client';
import { fullTake } from '@/lib/api/history';
import type { HistoryItem, Profile } from '@/lib/api/types';
import { setCloneSetting, useCloneSetting } from '@/lib/store/clone-settings';
import { selectCloneProfile } from '@/lib/store/reference';
import { cn } from '@/lib/utils';
import { runRendererTask } from '@/lib/global-error-recovery';
import { ConfirmDialog } from './confirm-dialog';
import { reuseWithFeedback } from './reuse-feedback';
import { displayTitle, formatRelative } from './format';
import {
  DESIGN_DRAFT_EVENT,
  designDraftFromTake,
  readDraft,
  replaceRecipe,
  restoreDesignProfile,
  writeDraft,
} from '@/features/design/design-draft';
import { useTtsReadiness } from '@/hooks/use-tts-readiness';
import {
  PreviewButton,
  VIRTUALIZE_ABOVE,
  profileListPresentation,
  selectedVoiceId,
} from './saved-voice-parts';
import { profileMatchesQuery } from './profile-search';

// ── Saved voices ────────────────────────────────────────────────────────────

export function SavedVoices({
  onSelected,
  library = false,
  actions,
  scrollRef,
}: {
  onSelected?: () => void;
  library?: boolean;
  actions?: ReactNode;
  scrollRef?: RefObject<HTMLDivElement | null>;
}) {
  const navigate = useNavigate();
  const { t, i18n } = useTranslation();
  const profiles = useProfiles();
  const ttsBlocker = useTtsReadiness();
  const deleteProfile = useDeleteProfile();
  const selectedProfileId = useCloneSetting('selectedProfileId');
  const [selectedDesignId, setSelectedDesignId] = useState(() => readDraft().profileId);
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  // One selected voice at a time: the one the current workspace is using.
  const activeId = selectedVoiceId(pathname, selectedProfileId, selectedDesignId);
  const [pendingDelete, setPendingDelete] = useState<Profile | null>(null);
  const [query, setQuery] = useState('');
  const [kind, setKind] = useState<'all' | Profile['kind']>('all');

  const allItems = profiles.data ?? [];
  const [grid, setGrid] = useState(true);
  const [alphabetical, setAlphabetical] = useState(false);
  const hasBothKinds =
    allItems.some((profile) => profile.kind === 'clone') &&
    allItems.some((profile) => profile.kind === 'design');
  const filter = hasBothKinds ? kind : 'all';
  const items = useMemo(() => {
    const filtered = allItems.filter(
      (profile) =>
        (filter === 'all' || profile.kind === filter) && profileMatchesQuery(profile, query),
    );
    if (alphabetical)
      filtered.sort((a, b) =>
        a.name.localeCompare(b.name, i18n.language, { numeric: true, sensitivity: 'base' }),
      );
    return filtered;
  }, [allItems, filter, query, alphabetical, i18n.language]);
  const showLibraryTools = library || allItems.length > 4;
  const presentation = profileListPresentation(items.length, library);
  const virtualizer = useVirtualizer({
    count: presentation === 'virtual' ? items.length : 0,
    getScrollElement: () => scrollRef?.current ?? null,
    estimateSize: () => 38,
    overscan: 6,
    getItemKey: (index) => items[index]?.id ?? index,
  });

  useEffect(() => {
    const sync = (event: Event) =>
      setSelectedDesignId(
        (event as CustomEvent<ReturnType<typeof readDraft>>).detail?.profileId ??
          readDraft().profileId,
      );
    window.addEventListener(DESIGN_DRAFT_EVENT, sync);
    return () => window.removeEventListener(DESIGN_DRAFT_EVENT, sync);
  }, []);

  /** Restore a saved design's complete recipe or select a clone reference. */
  const select = async (profile: Profile) => {
    if (profile.kind === 'design') {
      const current = readDraft();
      const restored = restoreDesignProfile(profile, current.seed);
      writeDraft(
        replaceRecipe(current, {
          attrs: restored.attrs,
          seed: restored.seed,
          profileId: restored.profileId,
          description: restored.description,
          picks: restored.picks,
          mapped: restored.mapped,
        }),
      );
      setCloneSetting('language', restored.language);
      onSelected?.();
      runRendererTask('Reuse take in voice design', () => navigate({ to: '/design' }));
      return;
    }
    selectCloneProfile(profile);
    onSelected?.();
    runRendererTask('Reuse take in voice cloning', () => navigate({ to: '/clone' }));
  };

  const confirmDelete = async () => {
    if (!pendingDelete) return;
    try {
      await deleteProfile.mutateAsync(pendingDelete.id);
    } catch {
      // The shared profile mutation reports the error and keeps this action retryable.
    }
  };

  if (profiles.isPending)
    return (
      <p role="status" className="p-4 text-sm text-muted-foreground">
        {t('preferences.loading')}
      </p>
    );
  // A refresh that fails keeps the voices already on screen.
  if (profiles.isError && !profiles.data)
    return (
      <div role="alert" className="p-4 text-sm">
        <p>{profiles.error.message}</p>
        <Button variant="ghost" onClick={() => void profiles.refetch()}>
          {t('backend.retry')}
        </Button>
      </div>
    );
  if (allItems.length === 0) {
    return (
      <div className="mx-auto flex min-h-72 max-w-md flex-col items-center justify-center px-6 py-10 text-center">
        {profiles.isError && <LoadFailed retry={() => void profiles.refetch()} />}
        <div className="mb-4 flex size-12 items-center justify-center rounded-2xl bg-primary/10 text-primary">
          <FingerprintIcon className="size-5" aria-hidden="true" />
        </div>
        <p className="text-[length:var(--text-label)] leading-relaxed text-muted-foreground">
          {t('clone.no_profiles')}
        </p>
        {library ? (
          <div className="mt-5 flex flex-wrap justify-center gap-2">
            <Button
              onClick={() =>
                runRendererTask('Open voice cloning', () => navigate({ to: '/clone' }))
              }
            >
              <FingerprintIcon />
              {t('clone.title')}
            </Button>
            <Button
              variant="outline"
              onClick={() =>
                runRendererTask('Open voice design', () => navigate({ to: '/design' }))
              }
            >
              <WandSparklesIcon />
              {t('designWorkspace.title')}
            </Button>
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <>
      {profiles.isError && <LoadFailed retry={() => void profiles.refetch()} />}
      {showLibraryTools ? (
        <div
          className={cn(
            'sticky top-0 z-30 px-2 backdrop-blur-xl',
            library
              ? 'flex flex-wrap items-center justify-between gap-3 bg-background/85 py-4'
              : 'flex flex-col gap-2 bg-sidebar/95 pt-1 pb-2',
          )}
        >
          {actions}
          {hasBothKinds ? (
            <div className={library ? 'flex items-center' : 'order-last'}>
              <ToggleGroup
                value={[filter]}
                onValueChange={(value) => {
                  const next = value[0];
                  if (next === 'all' || next === 'clone' || next === 'design') setKind(next);
                }}
                size="sm"
                aria-label={t('clone.saved_profiles')}
              >
                <ToggleGroupItem value="all">{t('clone.history_all')}</ToggleGroupItem>
                <ToggleGroupItem
                  value="clone"
                  aria-label={t('clone.title')}
                  title={t('clone.title')}
                >
                  <FingerprintIcon />
                  {library && (
                    <span className="hidden @min-[36rem]/library:inline">{t('clone.title')}</span>
                  )}
                </ToggleGroupItem>
                <ToggleGroupItem
                  value="design"
                  aria-label={t('designWorkspace.title')}
                  title={t('designWorkspace.title')}
                >
                  <WandSparklesIcon />
                  {library && (
                    <span className="hidden @min-[36rem]/library:inline">
                      {t('designWorkspace.title')}
                    </span>
                  )}
                </ToggleGroupItem>
              </ToggleGroup>
            </div>
          ) : null}
          <div
            className={
              library
                ? 'relative ms-auto min-w-0 flex-1 basis-36 @min-[42rem]/library:max-w-xs'
                : 'relative'
            }
          >
            <SearchIcon
              className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground"
              aria-hidden="true"
            />
            <Input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              aria-label={t('common.search')}
              placeholder={t('common.search')}
              className="h-8 bg-sidebar-accent/25 pl-8"
            />
          </div>
          {library && (
            <div className="flex items-center gap-1">
              <Button
                size="icon-sm"
                variant={alphabetical ? 'secondary' : 'ghost'}
                aria-label={t('cloneFlow.sort_name')}
                title={t(alphabetical ? 'cloneFlow.sort_recent' : 'cloneFlow.sort_name')}
                aria-pressed={alphabetical}
                onClick={() => setAlphabetical(!alphabetical)}
              >
                <ArrowDownAZIcon />
              </Button>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={t(grid ? 'segmentEditing.view_list' : 'projects.card_grid')}
                title={t(grid ? 'segmentEditing.view_list' : 'projects.card_grid')}
                onClick={() => setGrid(!grid)}
              >
                {grid ? <ListIcon /> : <LayoutGridIcon />}
              </Button>
            </div>
          )}
        </div>
      ) : null}
      {items.length === 0 ? (
        <p className="px-4 py-8 text-center text-[length:var(--text-label)] text-muted-foreground">
          {t('common.no_matches')}
        </p>
      ) : (
        <ul
          className={
            presentation === 'grid'
              ? grid
                ? 'grid grid-cols-[repeat(auto-fill,minmax(min(100%,16rem),1fr))] gap-4 px-2 pt-1'
                : 'flex flex-col divide-y divide-border/60 px-2'
              : presentation === 'virtual'
                ? 'relative w-full py-1'
                : 'flex flex-col gap-0.5 px-2 py-1'
          }
          style={
            presentation === 'virtual' ? { height: virtualizer.getTotalSize() + 8 } : undefined
          }
        >
          {(presentation === 'virtual'
            ? virtualizer.getVirtualItems().map((row) => ({
                profile: items[row.index]!,
                row,
              }))
            : items.map((profile) => ({ profile, row: null }))
          ).map(({ profile, row }) => {
            const design = profile.kind === 'design';
            const active = profile.id === activeId;
            const preview =
              profile.ref_audio_path || profile.locked_audio_path || profile.kind === 'design' ? (
                <PreviewButton
                  profile={profile}
                  ttsBlocker={ttsBlocker}
                  disabledLabel={t('engines.none_ready_title')}
                />
              ) : null;
            const edit = (
              <Button
                variant="ghost"
                size="icon-xs"
                aria-label={t('paneActions.edit')}
                title={t('paneActions.edit')}
                onClick={() => {
                  openTake(null);
                  setWorkspace({
                    editingProfileId: profile.id,
                    panel: null,
                  });
                  if (!library)
                    runRendererTask('Use saved voice in cloning', () => navigate({ to: '/clone' }));
                }}
              >
                <PencilIcon />
              </Button>
            );
            const remove = (
              <Button
                variant="ghost"
                size="icon-xs"
                className="text-muted-foreground hover:text-destructive"
                onClick={() => setPendingDelete(profile)}
                title={t('clone.delete_profile')}
                aria-label={t('clone.delete_profile')}
              >
                <Trash2Icon />
              </Button>
            );
            const type = t(design ? 'projects.designed_voice' : 'projects.cloned_voice');
            const icon = design ? (
              <WandSparklesIcon className="size-3 shrink-0" aria-hidden="true" />
            ) : (
              <FingerprintIcon className="size-3 shrink-0" aria-hidden="true" />
            );
            const date = formatRelative(profile.created_at, i18n.language);
            const note = profile.description?.trim();
            if (library) {
              const useVoice = (
                <Button
                  size="sm"
                  variant="secondary"
                  className="max-w-full"
                  aria-label={[t('gallery.use_voice'), profile.name].join(' · ')}
                  aria-description={type}
                  aria-pressed={active}
                  onClick={() => void select(profile)}
                >
                  <span className="truncate">{t('gallery.use_voice')}</span>
                </Button>
              );
              return (
                <li
                  key={profile.id}
                  className={cn(
                    grid
                      ? voiceCard
                      : 'flex min-w-0 flex-wrap items-center gap-3 rounded-lg p-2 hover:bg-muted/40',
                    active && 'bg-primary/5 ring-1 ring-primary/40',
                  )}
                >
                  {grid ? (
                    <VoiceCover id={profile.id}>
                      {preview ?? <span />}
                      {edit}
                    </VoiceCover>
                  ) : (
                    preview
                  )}
                  <div
                    className={cn(
                      'flex min-w-0 flex-1 items-start gap-3',
                      grid ? 'px-4 pt-1 pb-3' : 'basis-40',
                    )}
                  >
                    <VoiceAvatar id={profile.id} name={profile.name} imageUrl={profile.image_url} />
                    <div className="min-w-0 flex-1">
                      <button
                        type="button"
                        title={profile.name}
                        className="block max-w-full truncate rounded text-start text-base font-semibold tracking-tight hover:text-primary focus-visible:ring-2"
                        onClick={() => void select(profile)}
                      >
                        {profile.name}
                      </button>
                      <div className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
                        {icon}
                        <span className="truncate">{[type, date].filter(Boolean).join(' · ')}</span>
                      </div>
                      {note && (
                        <p title={note} className="mt-1.5 truncate text-sm text-muted-foreground">
                          {note}
                        </p>
                      )}
                    </div>
                  </div>
                  <div
                    className={cn(
                      'flex items-center gap-1',
                      grid ? 'mx-4 justify-between border-t border-border/50 py-2.5' : 'ms-auto',
                    )}
                  >
                    {useVoice}
                    {!grid && edit}
                    {remove}
                  </div>
                </li>
              );
            }
            return (
              <li
                key={profile.id}
                className={cn(
                  'group/profile relative flex h-9 items-center gap-2 rounded-lg px-2 hover:bg-sidebar-accent/70',
                  row && 'absolute right-2 left-2 top-0',
                  active &&
                    'bg-sidebar-accent/80 shadow-sm ring-1 ring-inset ring-sidebar-border/60',
                )}
                style={row ? { transform: `translateY(${row.start + 4}px)` } : undefined}
              >
                <button
                  type="button"
                  className="absolute inset-0 z-0 rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  title={[profile.name, date, note].filter(Boolean).join(' · ')}
                  aria-label={profile.name}
                  aria-pressed={active}
                  onClick={() => void select(profile)}
                />
                <ProfileAvatar
                  name={profile.name}
                  imageUrl={profile.image_url}
                  className="pointer-events-none size-6"
                />
                <p className="pointer-events-none flex min-w-0 flex-1 items-center gap-1 text-sm font-medium">
                  <span className="truncate">{profile.name}</span>
                  <span className="text-muted-foreground" title={type}>
                    {icon}
                  </span>
                </p>
                <div className="absolute right-2 z-10 flex items-center gap-0.5 rounded-md bg-sidebar bg-[linear-gradient(var(--sidebar-accent),var(--sidebar-accent))] p-0.5 opacity-0 shadow-sm ring-1 ring-sidebar-border/50 transition-opacity duration-150 group-hover/profile:opacity-100 group-focus-within/profile:opacity-100">
                  {preview}
                  {edit}
                  {remove}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <ConfirmDialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null);
        }}
        title={t('clone.delete_profile')}
        description={t('clone.delete_profile_confirm', {
          name: pendingDelete?.name ?? '',
        })}
        confirmLabel={t('common.delete')}
        onConfirm={confirmDelete}
      />
    </>
  );
}

// ── Recent takes ────────────────────────────────────────────────────────────

interface TakeRowProps {
  item: HistoryItem;
  onStar: (item: HistoryItem) => void;
  onReuse: (item: HistoryItem) => void | Promise<void>;
  onDelete: (item: HistoryItem) => void;
}

function TakeRow({ item, onStar, onReuse, onDelete }: TakeRowProps) {
  const navigate = useNavigate();
  const { t, i18n } = useTranslation();
  const starred = Boolean(item.starred);
  const selected = useSelectedTake();
  const isDesign = item.mode === 'design';
  const workspaceLabel = isDesign ? t('designWorkspace.title') : t('clone.title');
  return (
    <div
      className={cn(
        'group relative flex h-9 min-w-0 items-center rounded-lg px-2 transition-[background-color,box-shadow,backdrop-filter] duration-150 hover:bg-sidebar-accent/60 hover:shadow-[inset_0_1px_0_rgb(255_255_255/7%),0_6px_18px_rgb(0_0_0/9%)] hover:ring-1 hover:ring-inset hover:ring-sidebar-border/50 hover:backdrop-blur-xl',
        selected?.id === item.id && 'bg-sidebar-accent',
      )}
    >
      <button
        type="button"
        aria-pressed={selected?.id === item.id}
        onClick={() => {
          if (isDesign) {
            openTake(item);
            runRendererTask('Open design take', () => navigate({ to: '/design' }));
          } else {
            openTake(item);
            runRendererTask('Open cloned take', () => navigate({ to: '/clone' }));
          }
        }}
        className="flex h-full min-w-0 flex-1 items-center gap-2 rounded text-left text-[length:var(--text-label)] outline-none focus-visible:ring-2 focus-visible:ring-ring"
        title={[
          item.text,
          workspaceLabel,
          formatClock(item.duration_seconds ?? 0),
          formatRelative(item.created_at, i18n.language),
        ].join(' · ')}
      >
        {starred ? (
          <StarIcon className="size-3.5 shrink-0 fill-current text-warning" />
        ) : (
          <HistoryIcon className="size-3.5 shrink-0 text-muted-foreground" />
        )}
        <span className="truncate">{displayTitle(item.text)}</span>
      </button>
      {item.audio_path && (
        <PlayInDockButton
          src={audioUrl(item.audio_path)}
          source={'take-' + item.id}
          title={displayTitle(item.text)}
          kind={takePlaybackKind(item.mode)}
          duration={item.duration_seconds}
        />
      )}
      <div
        className={cn(
          'pointer-events-none absolute z-10 flex items-center gap-0.5 rounded-md bg-sidebar bg-[linear-gradient(var(--sidebar-accent),var(--sidebar-accent))] p-0.5 opacity-0 shadow-sm ring-1 ring-sidebar-border/50 transition-opacity group-hover:pointer-events-auto group-hover:opacity-100 group-focus-within:pointer-events-auto group-focus-within:opacity-100',
          item.audio_path ? 'end-9' : 'end-1',
        )}
      >
        <Button
          variant="ghost"
          size="icon-xs"
          onClick={() => onStar(item)}
          aria-pressed={starred}
          aria-label={starred ? t('clone.history_unstar') : t('clone.history_star')}
          className={cn(starred && 'text-warning hover:text-warning')}
        >
          <StarIcon className={cn(starred && 'fill-current')} />
        </Button>
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label={t('clone.history_reuse')}
          title={t('clone.history_reuse')}
          onClick={() => void onReuse(item)}
        >
          <Redo2Icon data-icon="inline-start" />
        </Button>
        {item.audio_path && (
          <SaveAudioButton
            url={audioUrl(item.audio_path)}
            suggestedName={`voicestudio-${item.id}.wav`}
            label={t('projects.export')}
            iconOnly
          />
        )}
        <Button
          variant="ghost"
          size="icon-xs"
          className="text-muted-foreground hover:text-destructive"
          onClick={() => onDelete(item)}
          aria-label={t('clone.history_delete')}
        >
          <Trash2Icon />
        </Button>
      </div>
    </div>
  );
}

interface VirtualTakesProps {
  items: HistoryItem[];
  scrollRef: RefObject<HTMLDivElement | null>;
  rowProps: Omit<TakeRowProps, 'item'>;
}

function VirtualTakes({ items, scrollRef, rowProps }: VirtualTakesProps) {
  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 42,
    overscan: 6,
    getItemKey: (index) => items[index]?.id ?? index,
  });
  return (
    <div className="relative w-full" style={{ height: virtualizer.getTotalSize() }}>
      {virtualizer.getVirtualItems().map((row) => {
        const item = items[row.index];
        if (!item) return null;
        return (
          <div
            key={row.key}
            ref={virtualizer.measureElement}
            data-index={row.index}
            className="absolute top-0 left-0 w-full px-2 pb-1.5"
            style={{ transform: `translateY(${row.start}px)` }}
          >
            <TakeRow item={item} {...rowProps} />
          </div>
        );
      })}
    </div>
  );
}

interface RecentTakesProps {
  scrollRef: RefObject<HTMLDivElement | null>;
}

function RecentTakes({ scrollRef }: RecentTakesProps) {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const history = useHistory();
  const deleteItem = useDeleteHistoryItem();
  const clearHistory = useClearHistory();
  const toggleStarred = useToggleStarred();
  const [filter, setFilter] = useState<'all' | 'clone' | 'design' | 'starred'>('all');
  const [confirmClear, setConfirmClear] = useState(false);

  const items = useMemo(() => {
    const all = (history.data ?? []).filter(isVoiceWorkspaceTake);
    if (filter === 'starred') return all.filter((item) => Boolean(item.starred));
    if (filter === 'clone') return all.filter((item) => !item.mode || item.mode === 'clone');
    if (filter === 'design') return all.filter((item) => item.mode === 'design');
    return all;
  }, [history.data, filter]);

  const rowProps: Omit<TakeRowProps, 'item'> = {
    onStar: (item) => toggleStarred.mutate({ id: item.id, starred: !item.starred }),
    onReuse: (item) =>
      reuseWithFeedback(async () => {
        if (item.mode === 'design') {
          writeDraft(designDraftFromTake(await fullTake(item)));
          setCloneSetting('language', item.language || 'Auto');
          openTake(null);
          await navigate({ to: '/design' });
          return;
        }
        if (await reuseTake(item)) await navigate({ to: '/clone' });
      }, t),
    onDelete: (item) => deleteItem.mutate(item.id),
  };

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-1 px-2 pt-2 pb-1">
        <ToggleGroup
          value={[filter]}
          onValueChange={(value) => {
            const next = value[0];
            if (next === 'all' || next === 'clone' || next === 'design' || next === 'starred')
              setFilter(next);
          }}
          size="sm"
          aria-label={t('clone.history_title')}
        >
          <ToggleGroupItem value="all">{t('clone.history_all')}</ToggleGroupItem>
          <ToggleGroupItem value="clone" aria-label={t('clone.title')} title={t('clone.title')}>
            <FingerprintIcon />
          </ToggleGroupItem>
          <ToggleGroupItem
            value="design"
            aria-label={t('designWorkspace.title')}
            title={t('designWorkspace.title')}
          >
            <WandSparklesIcon />
          </ToggleGroupItem>
          <ToggleGroupItem
            value="starred"
            aria-label={t('clone.history_starred')}
            title={t('clone.history_starred')}
          >
            <StarIcon />
          </ToggleGroupItem>
        </ToggleGroup>
        {(history.data?.length ?? 0) > 0 ? (
          <Button
            variant="ghost"
            size="xs"
            className="shrink-0 text-muted-foreground hover:text-destructive"
            aria-label={t('clone.history_clear')}
            title={t('clone.history_clear')}
            onClick={() => setConfirmClear(true)}
          >
            <Trash2Icon data-icon="inline-start" />
            <span className="sr-only">{t('clone.history_clear')}</span>
          </Button>
        ) : null}
      </div>
      {history.isError && history.data && <LoadFailed retry={() => void history.refetch()} />}
      {history.isPending ? (
        <p role="status" className="p-4 text-sm text-muted-foreground">
          {t('preferences.loading')}
        </p>
      ) : history.isError && !history.data ? (
        <div role="alert" className="p-4 text-sm">
          <p>{history.error.message}</p>
          <Button variant="ghost" onClick={() => void history.refetch()}>
            {t('backend.retry')}
          </Button>
        </div>
      ) : items.length === 0 ? (
        <p className="px-4 py-8 text-center text-[length:var(--text-label)] text-muted-foreground">
          {t('clone.history_empty')}
        </p>
      ) : items.length > VIRTUALIZE_ABOVE ? (
        <VirtualTakes items={items} scrollRef={scrollRef} rowProps={rowProps} />
      ) : (
        <div className="flex flex-col gap-1.5 p-2">
          {items.map((item) => (
            <TakeRow key={item.id} item={item} {...rowProps} />
          ))}
        </div>
      )}
      <ConfirmDialog
        open={confirmClear}
        onOpenChange={setConfirmClear}
        title={t('clone.history_clear')}
        description={t('clone.history_clear_confirm')}
        confirmLabel={t('common.delete')}
        onConfirm={async () => {
          await clearHistory.mutateAsync();
        }}
      />
    </>
  );
}

// ── Sidebar ─────────────────────────────────────────────────────────────────

export function VoicesSidebar({
  initialTab = 'voices',
  onVoiceSelected,
}: {
  initialTab?: 'voices' | 'takes';
  onVoiceSelected?: () => void;
}) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<'voices' | 'takes'>(initialTab);
  // The tab can also be chosen from outside (command palette, shortcuts) without remounting the list.
  useEffect(() => setTab(initialTab), [initialTab]);
  const scrollRef = useRef<HTMLDivElement>(null);

  return (
    <Card
      size="sm"
      className="@container/library flex min-h-0 min-w-0 flex-1 flex-col rounded-none bg-transparent py-0 ring-0"
    >
      <Tabs
        value={tab}
        onValueChange={(value) => {
          if (value === 'voices' || value === 'takes') setTab(value);
          setWorkspace({ libraryTab: value });
        }}
        className="flex min-h-0 flex-1 flex-col gap-0"
      >
        <div className="px-2 py-2">
          <TabsList
            variant="line"
            className="flex w-full min-w-0 justify-start gap-1 border-b border-border bg-transparent p-0"
          >
            <TabsTrigger
              value="voices"
              title={t('clone.saved_profiles')}
              aria-label={t('clone.saved_profiles')}
              className="min-w-0 flex-initial rounded-md px-2 text-muted-foreground hover:text-foreground after:inset-x-2! after:bottom-0! after:rounded-full data-active:text-sidebar-foreground"
            >
              <UsersRoundIcon aria-hidden="true" />
              <span className="min-w-0 truncate">{t('clone.savedTab')}</span>
            </TabsTrigger>
            <TabsTrigger
              value="takes"
              title={t('clone.history_title')}
              aria-description={t('clone.history_title')}
              className="min-w-0 flex-initial rounded-md px-2 text-muted-foreground hover:text-foreground after:inset-x-2! after:bottom-0! after:rounded-full data-active:text-sidebar-foreground"
            >
              <HistoryIcon aria-hidden="true" />
              <span className="min-w-0 truncate">{t('clone.recentsTab')}</span>
            </TabsTrigger>
          </TabsList>
        </div>
        <div
          ref={scrollRef}
          className="min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain [scrollbar-width:thin]"
        >
          <TabsContent value="voices">
            <SavedVoices onSelected={onVoiceSelected} scrollRef={scrollRef} />
          </TabsContent>
          <TabsContent value="takes">
            <RecentTakes scrollRef={scrollRef} />
          </TabsContent>
        </div>
      </Tabs>
    </Card>
  );
}
