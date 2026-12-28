import { ProjectLauncher } from './project-launcher';
import type { UseQueryResult } from '@tanstack/react-query';
import type { Profile, HistoryItem } from '@/lib/api/types';
import type { DubProject } from './project-format';
import type { LongformProject } from '../longform/project-library';
import type { RenderRecord } from './render-details';
import { type ExportRecord, type LibraryRow } from './project-actions';
import { LibraryEmptyState } from '@/components/library-empty-state';
import { PipelineFailure } from '@/components/pipeline-failure';
import { Link } from '@tanstack/react-router';
import {
  FolderOpenIcon,
  Grid2X2Icon,
  ListChecksIcon,
  ListIcon,
  SearchIcon,
  TrashIcon,
} from 'lucide-react';
import { Button, buttonVariants } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { type Filter } from './library-filter';
import type { Dispatch } from 'react';
import type { SetStateAction } from 'react';
import type { RefObject } from 'react';
import type { TFunction } from 'i18next';

const DUB = { to: '/dub', label: 'nav.dub' } as const;
const STORIES = { to: '/stories', label: 'nav.stories' } as const;
const AUDIOBOOK = { to: '/audiobook', label: 'projects.audiobook' } as const;
const VOICE = { to: '/clone', label: 'nav.clone' } as const;

const EMPTY_DESTINATIONS = {
  all: [DUB, STORIES, AUDIOBOOK],
  dub: [DUB],
  stories: [STORIES],
  audiobooks: [AUDIOBOOK],
  profiles: [VOICE, { to: '/design', label: 'nav.design' }],
  transcripts: [{ to: '/transcriptions', label: 'nav.transcribe' }],
  history: [VOICE],
  exports: [DUB, AUDIOBOOK],
} as const satisfies Record<Filter, readonly { to: string; label: string }[]>;

interface ProjectsToolbarProps {
  searchInput: RefObject<HTMLInputElement | null>;
  t: TFunction<'translation', undefined>;
  search: string;
  setSearch: Dispatch<SetStateAction<string>>;
  setSelected: Dispatch<SetStateAction<Set<string>>>;
  view: 'grid' | 'list';
  setView: Dispatch<SetStateAction<'grid' | 'list'>>;
  visible: LibraryRow[];
  locked: boolean;
  selectedRows: LibraryRow[];
  requestDelete: (targets: LibraryRow[]) => void;
  deletedCount: number;
  failure: string | null;
  error: string | null;
  setError: Dispatch<SetStateAction<string | null>>;
  queryError: Error | null | undefined;
  query: UseQueryResult<DubProject[], Error>;
  books: UseQueryResult<LongformProject[], Error>;
  profiles: UseQueryResult<Profile[]>;
  history: UseQueryResult<HistoryItem[]>;
  exports: UseQueryResult<ExportRecord[], Error>;
  renders: UseQueryResult<{ jobs: RenderRecord[] }, Error>;
  loading: boolean;
  rows: LibraryRow[];
  filterItems: { id: Filter; label: string; icon: typeof FolderOpenIcon }[];
  filter: Filter;
  /** False until every list behind the current filter has arrived. */
  counted: boolean;
}

export function ProjectsToolbar({
  searchInput,
  t,
  search,
  setSearch,
  setSelected,
  view,
  setView,
  visible,
  locked,
  selectedRows,
  requestDelete,
  deletedCount,
  failure,
  error,
  setError,
  queryError,
  query,
  books,
  profiles,
  history,
  exports,
  renders,
  loading,
  rows,
  filterItems,
  filter,
  counted,
}: ProjectsToolbarProps) {
  const overview = filter === 'all' && !search.trim();
  return (
    <>
      {overview && <ProjectLauncher />}
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="flex min-w-0 basis-full items-center gap-2 text-lg font-semibold tracking-tight @min-[36rem]/library:mr-auto @min-[36rem]/library:basis-auto">
          <span className="truncate">
            {overview && visible.length
              ? t('homeUi.continueWorking')
              : filterItems.find((item) => item.id === filter)?.label}
          </span>
          {counted && (
            <span className="rounded-md bg-muted/60 px-2 py-0.5 text-xs font-medium tabular-nums text-muted-foreground">
              {visible.length}
            </span>
          )}
        </h2>
        <div className="relative min-w-0 flex-1 @min-[36rem]/library:max-w-xs">
          <SearchIcon className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            type="search"
            className="pl-9"
            ref={searchInput}
            aria-label={t('projects.search_placeholder')}
            placeholder={t('common.search')}
            value={search}
            onChange={(event) => {
              setSearch(event.target.value);
              setSelected(new Set());
            }}
          />
        </div>
        {visible.length > 0 && (
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={t('projects.select_visible')}
            title={t('projects.select_visible')}
            disabled={locked}
            onClick={() => setSelected(new Set(visible.map((row) => row.key)))}
          >
            <ListChecksIcon />
          </Button>
        )}
        <div className="flex rounded-lg border border-border/50 bg-muted/20 p-0.5">
          <Button
            size="icon-sm"
            variant={view === 'grid' ? 'secondary' : 'ghost'}
            aria-label={t('projects.card_grid')}
            aria-pressed={view === 'grid'}
            onClick={() => setView('grid')}
          >
            <Grid2X2Icon />
          </Button>
          <Button
            size="icon-sm"
            variant={view === 'list' ? 'secondary' : 'ghost'}
            aria-label={t('projects.list')}
            aria-pressed={view === 'list'}
            onClick={() => setView('list')}
          >
            <ListIcon />
          </Button>
        </div>
      </div>
      {selectedRows.length > 0 && (
        <div className="flex flex-wrap items-center justify-end gap-2 rounded-xl bg-primary/5 p-2">
          <Button
            size="sm"
            variant="ghost"
            disabled={locked}
            onClick={() => setSelected(new Set())}
          >
            {t('common.clear')}
          </Button>
          <Button
            size="sm"
            variant="destructive"
            disabled={locked}
            onClick={() => requestDelete(selectedRows)}
          >
            <TrashIcon />
            {t('projects.delete_selected', { count: selectedRows.length })}
          </Button>
        </div>
      )}
      {deletedCount > 0 && (
        <p role="status" className="text-sm text-muted-foreground">
          {t('projects.deleted_count', { count: deletedCount })}
        </p>
      )}
      {failure && (
        <PipelineFailure
          fallback={failure}
          onDismiss={error ? () => setError(null) : undefined}
          action={
            queryError ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  setError(null);
                  void query.refetch();
                  void books.refetch();
                  void profiles.refetch();
                  void history.refetch();
                  void exports.refetch();
                  void renders.refetch();
                }}
              >
                {t('common.retry')}
              </Button>
            ) : undefined
          }
        />
      )}
      {loading && rows.length === 0 && <p role="status">{t('common.loading')}</p>}
      {!failure && !loading && visible.length === 0 && (
        <LibraryEmptyState
          icon={search.trim() ? SearchIcon : filterItems.find((item) => item.id === filter)!.icon}
          title={
            search.trim()
              ? t('projects.no_matches', { query: search.trim() })
              : t(
                  filter === 'all' ||
                    filter === 'dub' ||
                    filter === 'stories' ||
                    filter === 'audiobooks'
                    ? 'projects.empty'
                    : 'common.empty',
                )
          }
        >
          {search.trim() ? (
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setSearch('');
                searchInput.current?.focus();
              }}
            >
              {t('languagePicker.clearSearch')}
            </Button>
          ) : (
            !overview &&
            EMPTY_DESTINATIONS[filter].map(({ to, label }) => (
              <Link key={to} to={to} className={buttonVariants({ variant: 'outline', size: 'sm' })}>
                {t(label)}
              </Link>
            ))
          )}
        </LibraryEmptyState>
      )}
    </>
  );
}
