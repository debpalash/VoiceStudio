import { formatDuration } from '../longform/render-eta';
import { useProjectActions, type ExportRecord, type LibraryRow } from './project-actions';
import { ProjectHandoff } from './project-handoff';
import { SecondarySidebar } from '@/components/workspace-sidebar';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { useLongformSession, type Mode } from '../longform/longform-session';
import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate, useSearch } from '@tanstack/react-router';
import { dubProjectsQuery, longformProjectsQuery } from './project-queries';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  AudioLinesIcon,
  BookOpenIcon,
  DownloadIcon,
  FilmIcon,
  FingerprintIcon,
  FolderOpenIcon,
  MicIcon,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useDeleteProfile } from '@/hooks/use-profiles';
import { apiJson, describeError } from '@/lib/api/client';
import { useProfiles } from '@/hooks/use-profiles';
import { useHistory } from '@/hooks/use-history';
import {
  loadTranscriptions,
  subscribeTranscriptions,
  type TranscriptEntry,
} from '@shared/utils/transcriptionsStore';
import { preferredTranscript } from '@shared/utils/transcriptionFormat';
import { useDubSession } from '../dub/dub-session';
import { useHasStagedDubInputs } from '../dub/dub-input-selection';
import { timestamp } from './project-format';
import { renderRecipe, type RenderRecord } from './render-details';
import { LIBRARY_KINDS, countByFilter, matchesFilter, type Filter } from './library-filter';
import { ProjectsToolbar } from './projects-toolbar';
import { ProjectLibraryRows } from './project-library-rows';
import { ProjectsDeleteDialog } from './projects-delete-dialog';

export function ProjectsPage() {
  const hasStagedInputs = useHasStagedDubInputs();
  const { t } = useTranslation();
  const navigate = useNavigate();
  const projectSearch = useSearch({
    strict: false,
    select: (search) => search.q ?? '',
  });
  const projectSearchSelection = useLocation({
    select: ({ state }) =>
      'projectSearchSelection' in state && typeof state.projectSearchSelection === 'string'
        ? state.projectSearchSelection
        : undefined,
  });
  const client = useQueryClient();
  const session = useDubSession();
  const longform = useLongformSession();
  const profiles = useProfiles();
  const deleteProfile = useDeleteProfile();
  const history = useHistory();
  const [transcripts, setTranscripts] = useState<TranscriptEntry[]>(loadTranscriptions);
  const [rename, setRename] = useState('');
  const searchInput = useRef<HTMLInputElement>(null);
  const [search, setSearch] = useState(projectSearch);
  const [filter, setFilter] = useState<Filter>('all');
  const [view, setView] = useState<'grid' | 'list'>('list');
  const [confirm, setConfirm] = useState<{
    id: string;
    kind: 'dub' | Mode;
    action: 'open' | 'rename';
  } | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [deleting, setDeleting] = useState<LibraryRow[] | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deletedCount, setDeletedCount] = useState(0);
  const cancelDelete = useRef<HTMLButtonElement>(null);
  const scrollRef = useRef<HTMLElement>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const projectLoad = useRef<AbortController | null>(null);
  useLayoutEffect(() => () => projectLoad.current?.abort(), []);
  const [error, setError] = useState<string | null>(null);
  const query = useQuery(dubProjectsQuery);
  const books = useQuery(longformProjectsQuery);
  const exports = useQuery({
    queryKey: ['export-history'],
    queryFn: ({ signal }) => apiJson<ExportRecord[]>('/export/history', { signal }),
  });
  const renders = useQuery({
    queryKey: ['longform-jobs'],
    queryFn: ({ signal }) => apiJson<{ jobs: RenderRecord[] }>('/longform/jobs', { signal }),
  });

  useEffect(() => {
    return subscribeTranscriptions(setTranscripts);
  }, []);

  useEffect(() => {
    setSearch(projectSearch);
    setFilter('all');
    setSelected(new Set());
  }, [projectSearch, projectSearchSelection]);

  const { locked, apply, requestDelete, deleteRows, useProfile, reuseTake, reveal } =
    useProjectActions({
      session,
      longform,
      client,
      navigate,
      t,
      confirm,
      rename,
      deleting,
      busy,
      setBusy,
      setError,
      setConfirm,
      setDeleting,
      setDeleteError,
      setDeletedCount,
      setSelected,
      pending,
      projectLoad,
      deleteProfile,
      profiles,
    });

  const rows = useMemo<LibraryRow[]>(() => {
    const result: LibraryRow[] = [];
    for (const project of query.data || []) {
      result.push({
        key: 'dub:' + project.id,
        id: project.id,
        name: project.name,
        kind: 'dub',
        projectKind: 'dub',
        subtitle: project.duration && project.duration > 0 ? formatDuration(project.duration) : '',
        updatedAt: timestamp(project.updated_at),
      });
    }
    for (const project of books.data || []) {
      result.push({
        key: project.mode + ':' + project.id,
        id: project.id,
        name: project.name,
        kind: project.mode === 'stories' ? 'stories' : 'audiobooks',
        projectKind: project.mode,
        // The type label already says Stories or Audiobooks; no second copy of it.
        subtitle: '',
        updatedAt: timestamp(project.updatedAt),
      });
    }
    for (const profile of profiles.data || []) {
      result.push({
        key: 'profile:' + profile.id,
        id: profile.id,
        name: profile.name,
        kind: 'profiles',
        subtitle: t(
          profile.kind === 'design' ? 'projects.designed_voice' : 'projects.cloned_voice',
        ),
        updatedAt: timestamp(profile.created_at),
        profile,
      });
    }
    for (const transcript of transcripts) {
      result.push({
        key: 'transcript:' + transcript.id,
        id: String(transcript.id),
        name: preferredTranscript(transcript) || t('projects.transcription'),
        kind: 'transcripts',
        subtitle: transcript.language === 'unknown' ? '' : transcript.language,
        updatedAt: timestamp(transcript.timestamp),
        transcript,
      });
    }
    for (const take of history.data || []) {
      result.push({
        key: 'take:' + take.id,
        id: take.id,
        name: take.text || t('projects.generated_audio'),
        kind: 'history',
        subtitle: take.language || take.mode,
        updatedAt: timestamp(take.created_at),
        take,
      });
    }
    for (const record of exports.data || []) {
      result.push({
        key: 'export:' + record.id,
        id: record.id,
        name:
          record.filename || record.destination_path.split(/[\\/]/).pop() || t('projects.export'),
        kind: 'exports',
        subtitle: record.mode || '',
        updatedAt: timestamp(record.created_at),
        export: record,
      });
    }
    for (const render of renders.data?.jobs || []) {
      result.push({
        key: 'render:' + render.job_id,
        id: render.job_id,
        name: render.title || render.output,
        kind: render.type === 'story' ? 'stories' : 'audiobooks',
        subtitle: renderRecipe(render),
        updatedAt: timestamp(render.created_at),
        render,
      });
    }
    return result.sort((a, b) => b.updatedAt - a.updatedAt);
  }, [
    books.data,
    exports.data,
    history.data,
    profiles.data,
    query.data,
    renders.data,
    t,
    transcripts,
  ]);

  const counts = useMemo(() => countByFilter(rows.map((row) => row.kind)), [rows]);
  // A count is shown only once every list it adds up has arrived.
  const counted: Partial<Record<Filter, boolean>> = {
    all: Boolean(query.data && books.data && renders.data),
    dub: Boolean(query.data),
    stories: Boolean(books.data && renders.data),
    audiobooks: Boolean(books.data && renders.data),
    profiles: Boolean(profiles.data),
    history: Boolean(history.data),
    exports: Boolean(exports.data),
  };
  const visible = rows.filter((row) => {
    if (!matchesFilter(row.kind, filter)) return false;
    const term = search.trim().toLocaleLowerCase();
    return !term || `${row.name} ${row.subtitle}`.toLocaleLowerCase().includes(term);
  });
  const selectedRows = visible.filter((row) => selected.has(row.key));
  const filterItems: {
    id: Filter;
    label: string;
    icon: typeof FolderOpenIcon;
  }[] = [
    { id: 'all', label: t('projects.all_projects'), icon: FolderOpenIcon },
    { id: 'dub', label: t('projects.dub_projects'), icon: FilmIcon },
    { id: 'stories', label: t('projects.stories'), icon: AudioLinesIcon },
    { id: 'audiobooks', label: t('projects.audiobooks'), icon: BookOpenIcon },
    {
      id: 'profiles',
      label: t('projects.voice_profiles'),
      icon: FingerprintIcon,
    },
    { id: 'transcripts', label: t('projects.transcripts'), icon: MicIcon },
    { id: 'history', label: t('projects.history'), icon: AudioLinesIcon },
    { id: 'exports', label: t('projects.exports'), icon: DownloadIcon },
  ];
  const queryError = [
    query.error,
    books.error,
    profiles.error,
    history.error,
    exports.error,
    renders.error,
  ].find(Boolean);
  const failure = error || (queryError ? describeError(queryError) : null);
  const loading =
    query.isPending ||
    books.isPending ||
    profiles.isPending ||
    history.isPending ||
    exports.isPending ||
    renders.isPending;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        <h1 className="text-sm font-medium">{t('projects.title')}</h1>
        <div className="ms-auto shrink-0">
          <ProjectHandoff
            disabled={locked}
            selection={
              selectedRows.length === 1 && selectedRows[0].projectKind
                ? {
                    id: selectedRows[0].id,
                    kind: selectedRows[0].projectKind,
                    name: selectedRows[0].name,
                  }
                : undefined
            }
          />
        </div>
      </WorkspaceHeader>
      <div className="flex min-h-0 flex-1 @max-[40rem]:flex-col">
        <SecondarySidebar
          title={t('projects.title')}
          icon={FolderOpenIcon}
          size="compact"
          variant="navigation"
          className="space-y-0.5"
        >
          {filterItems.map((item) => {
            const Icon = item.icon;
            return (
              <Fragment key={item.id}>
                {item.id === LIBRARY_KINDS[0] && (
                  <p className="px-2.5 pt-3 pb-1 text-[11px] font-medium text-muted-foreground">
                    {t('projects.library_group')}
                  </p>
                )}
                <Button
                  title={item.label}
                  className="h-8 w-full justify-start gap-2.5 rounded-lg px-2.5 font-normal [&_svg]:text-muted-foreground"
                  variant={filter === item.id ? 'secondary' : 'ghost'}
                  aria-pressed={filter === item.id}
                  onClick={() => {
                    setFilter(item.id);
                    setSelected(new Set());
                  }}
                >
                  <Icon />
                  <span className="min-w-0 flex-1 truncate text-left">{item.label}</span>
                  <span className="px-1 text-[11px] tabular-nums text-muted-foreground">
                    {counted[item.id] === false ? '' : counts[item.id]}
                  </span>
                </Button>
              </Fragment>
            );
          })}
        </SecondarySidebar>
        <section
          ref={scrollRef}
          className="@container/library min-w-0 flex-1 overflow-y-auto px-4 py-5 lg:px-6"
        >
          <div className="mx-auto max-w-6xl space-y-4">
            <ProjectsToolbar
              searchInput={searchInput}
              t={t}
              search={search}
              setSearch={setSearch}
              setSelected={setSelected}
              view={view}
              setView={setView}
              visible={visible}
              locked={locked}
              selectedRows={selectedRows}
              requestDelete={requestDelete}
              deletedCount={deletedCount}
              failure={failure}
              error={error}
              setError={setError}
              queryError={queryError}
              query={query}
              books={books}
              profiles={profiles}
              history={history}
              exports={exports}
              renders={renders}
              loading={loading}
              rows={rows}
              filterItems={filterItems}
              filter={filter}
              counted={counted[filter] !== false}
            />
            <ProjectLibraryRows
              visible={visible}
              t={t}
              view={view}
              locked={locked}
              selected={selected}
              setSelected={setSelected}
              setConfirm={setConfirm}
              useProfile={useProfile}
              navigate={navigate}
              reuseTake={reuseTake}
              reveal={reveal}
              setRename={setRename}
              requestDelete={requestDelete}
              confirm={confirm}
              rename={rename}
              apply={apply}
              hasStagedInputs={hasStagedInputs}
              busy={busy}
              scrollRef={scrollRef}
            />
          </div>
        </section>
      </div>
      <ProjectsDeleteDialog
        deleting={deleting}
        busy={busy}
        setDeleting={setDeleting}
        cancelDelete={cancelDelete}
        t={t}
        deleteError={deleteError}
        locked={locked}
        deleteRows={deleteRows}
      />
    </div>
  );
}
