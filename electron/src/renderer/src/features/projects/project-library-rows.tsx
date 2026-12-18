import { projectDisplayName } from './project-format';
import type { Profile, HistoryItem } from '@/lib/api/types';
import type { UseNavigateResult } from '@tanstack/react-router';
import { type ExportRecord, type LibraryRow } from './project-actions';
import { PlayInDockButton } from '@/components/now-playing-dock';
import { takePlaybackKind } from '@/lib/audio/playback-kind';
import { ProfileAvatar } from '@/components/profile-avatar';
import { type Mode } from '../longform/longform-session';
import {
  AudioLinesIcon,
  BookOpenIcon,
  ClockIcon,
  DownloadIcon,
  FileTextIcon,
  FilmIcon,
  FingerprintIcon,
  FolderOpenIcon,
  PencilIcon,
  TrashIcon,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { reuseWithFeedback } from '../clone/reuse-feedback';
import { Input } from '@/components/ui/input';
import { VirtualGrid, VirtualList } from '@/components/virtual-list';
import { apiPath } from '@/lib/api/client';
import { runRendererTask } from '@/lib/global-error-recovery';
import { isImeComposing } from '@/lib/ime';
import { patchCloneSettings } from '@/lib/store/clone-settings';
import { preferredTranscript } from '@shared/utils/transcriptionFormat';
import { RenderDisclosure } from './render-details';
import type { Dispatch } from 'react';
import type { SetStateAction } from 'react';
import type { RefObject } from 'react';
import type { TFunction } from 'i18next';

function when(value: number): string {
  if (!value) return '';
  return new Intl.DateTimeFormat([], {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(value);
}

interface ProjectLibraryRowsProps {
  visible: LibraryRow[];
  t: TFunction<'translation', undefined>;
  view: 'grid' | 'list';
  locked: boolean;
  selected: Set<string>;
  setSelected: Dispatch<SetStateAction<Set<string>>>;
  setConfirm: Dispatch<
    SetStateAction<{ id: string; kind: 'dub' | Mode; action: 'open' | 'rename' } | null>
  >;
  useProfile: (profile: Profile) => Promise<void>;
  navigate: UseNavigateResult<string>;
  reuseTake: (listed: HistoryItem) => Promise<void>;
  reveal: (record: ExportRecord) => Promise<void>;
  setRename: Dispatch<SetStateAction<string>>;
  requestDelete: (targets: LibraryRow[]) => void;
  confirm: { id: string; kind: 'dub' | Mode; action: 'open' | 'rename' } | null;
  rename: string;
  apply: () => Promise<void>;
  hasStagedInputs: boolean;
  busy: boolean;
  scrollRef: RefObject<HTMLElement | null>;
}

export function ProjectLibraryRows({
  visible,
  t,
  view,
  locked,
  selected,
  setSelected,
  setConfirm,
  useProfile,
  navigate,
  reuseTake,
  reveal,
  setRename,
  requestDelete,
  confirm,
  rename,
  apply,
  hasStagedInputs,
  busy,
  scrollRef,
}: ProjectLibraryRowsProps) {
  return (
    <div>
      {(() => {
        const renderRow = (row: (typeof visible)[number]) => {
          const typeLabel = t(
            row.kind === 'dub'
              ? 'projects.dub_projects'
              : row.kind === 'stories'
                ? 'projects.stories'
                : row.kind === 'audiobooks'
                  ? 'projects.audiobooks'
                  : row.kind === 'profiles'
                    ? 'projects.voice_profiles'
                    : row.kind === 'transcripts'
                      ? 'projects.transcripts'
                      : row.kind === 'history'
                        ? 'projects.history'
                        : 'projects.exports',
          );
          return (
            <article
              key={row.key}
              className={cn(
                'flex min-w-0 rounded-xl border border-border/50 bg-card/50 transition-colors hover:border-primary/30 hover:bg-muted/30 focus-within:border-primary/50',
                view === 'grid'
                  ? 'h-full flex-col gap-4 p-4'
                  : 'flex-wrap items-center gap-3 px-4 py-3.5',
                selected.has(row.key) && 'border-primary/50 bg-primary/10',
              )}
            >
              <div
                className={cn(
                  'min-w-0 flex-1 items-center gap-3',
                  view === 'list' ? 'flex basis-48' : 'grid grid-cols-[1fr_auto] content-start',
                )}
              >
                <input
                  type="checkbox"
                  className={cn(
                    'size-4 shrink-0 accent-primary',
                    view === 'grid' && 'col-start-2 row-start-1',
                  )}
                  disabled={locked}
                  aria-label={t('projects.select_item', { name: row.name })}
                  checked={selected.has(row.key)}
                  onChange={(event) => {
                    const checked = event.target.checked;
                    setSelected((current) => {
                      const next = new Set(current);
                      if (checked) next.add(row.key);
                      else next.delete(row.key);
                      return next;
                    });
                  }}
                />
                {row.profile ? (
                  <ProfileAvatar name={row.profile.name} imageUrl={row.profile.image_url} />
                ) : (
                  <div
                    className={cn(
                      'flex size-10 shrink-0 items-center justify-center rounded-xl [&_svg]:size-5',
                      row.kind === 'dub'
                        ? 'bg-primary/15 text-primary'
                        : row.kind === 'stories' || row.kind === 'audiobooks'
                          ? 'bg-amber-500/10 text-amber-700 dark:text-amber-300'
                          : 'bg-teal-500/10 text-teal-700 dark:text-teal-300',
                    )}
                  >
                    {row.kind === 'dub' ? (
                      <FilmIcon className="size-4" />
                    ) : row.kind === 'audiobooks' ? (
                      <BookOpenIcon className="size-4" />
                    ) : row.kind === 'profiles' ? (
                      <FingerprintIcon className="size-4" />
                    ) : row.kind === 'transcripts' ? (
                      <FileTextIcon className="size-4" />
                    ) : row.kind === 'exports' ? (
                      <DownloadIcon className="size-4" />
                    ) : (
                      <AudioLinesIcon className="size-4" />
                    )}
                  </div>
                )}
                <div className={cn('min-w-0 flex-1', view === 'grid' && 'col-span-2')}>
                  {row.projectKind ? (
                    <Button
                      className="h-auto max-w-full justify-start p-0 text-start font-medium whitespace-normal hover:bg-transparent"
                      variant="ghost"
                      disabled={locked}
                      onClick={() =>
                        setConfirm({
                          id: row.id,
                          kind: row.projectKind!,
                          action: 'open',
                        })
                      }
                    >
                      <span title={row.name} className="line-clamp-2 [overflow-wrap:anywhere]">
                        {row.kind === 'dub' ? projectDisplayName(row.name) : row.name}
                      </span>
                    </Button>
                  ) : (
                    <h2
                      dir="auto"
                      className="line-clamp-2 text-sm font-medium [overflow-wrap:anywhere]"
                    >
                      {row.name}
                    </h2>
                  )}
                  <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground [overflow-wrap:anywhere]">
                    <span>{typeLabel}</span>
                    {row.subtitle && <span>{row.subtitle}</span>}
                    {row.updatedAt > 0 && (
                      <span className="inline-flex items-center gap-1">
                        <ClockIcon className="size-3" />
                        {when(row.updatedAt)}
                      </span>
                    )}
                  </p>
                  {row.render ? <RenderDisclosure render={row.render} /> : null}
                </div>
              </div>
              <div className="ms-auto flex max-w-full flex-wrap items-center justify-end gap-1 text-muted-foreground">
                {row.profile && (
                  <Button size="sm" variant="outline" onClick={() => void useProfile(row.profile!)}>
                    {t('clone.select_profile')}
                  </Button>
                )}
                {row.transcript && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      const transcript = row.transcript!;
                      patchCloneSettings({
                        text: preferredTranscript(transcript),
                        ...(transcript.language && transcript.language !== 'unknown'
                          ? { language: transcript.language }
                          : {}),
                      });
                      runRendererTask('Open profile in voice cloning', () =>
                        navigate({ to: '/clone' }),
                      );
                    }}
                  >
                    <FileTextIcon />
                    {t('clone.text_label')}
                  </Button>
                )}
                {row.take && (
                  <>
                    <PlayInDockButton
                      src={apiPath('/audio/' + encodeURIComponent(row.take.audio_path))}
                      source={'take-' + row.take.id}
                      title={row.name}
                      kind={takePlaybackKind(row.take.mode)}
                      duration={row.take.duration_seconds}
                    />
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => void reuseWithFeedback(() => reuseTake(row.take!), t)}
                    >
                      {t('clone.history_reuse')}
                    </Button>
                  </>
                )}
                {row.export && (
                  <Button size="sm" variant="outline" onClick={() => void reveal(row.export!)}>
                    <FolderOpenIcon />
                    {t('clone.reveal')}
                  </Button>
                )}
                {row.render && (
                  <PlayInDockButton
                    src={apiPath('/audio/' + encodeURIComponent(row.render.output))}
                    source={'projects-render-' + row.render.job_id}
                    title={row.name}
                    kind={row.render.type === 'story' ? 'story' : 'audiobook'}
                  />
                )}
                {row.projectKind && (
                  <>
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={t('sidebar.rename') + ' ' + row.name}
                      disabled={locked}
                      onClick={() => {
                        setRename(row.name);
                        setConfirm({
                          id: row.id,
                          kind: row.projectKind!,
                          action: 'rename',
                        });
                      }}
                    >
                      <PencilIcon />
                    </Button>
                  </>
                )}
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={t('common.delete') + ' ' + row.name}
                  disabled={locked}
                  onClick={() => requestDelete([row])}
                >
                  <TrashIcon />
                </Button>
              </div>
              {row.projectKind && confirm?.id === row.id && confirm.kind === row.projectKind && (
                <div className="flex w-full flex-wrap items-center gap-3 rounded-lg bg-muted/40 p-3 text-sm">
                  {confirm.action === 'rename' ? (
                    <Input
                      className="min-w-48 flex-1"
                      autoFocus
                      aria-label={t('stories.projectName')}
                      value={rename}
                      onChange={(event) => setRename(event.target.value)}
                      disabled={locked}
                      onKeyDown={(event) => {
                        if (isImeComposing(event)) return;
                        if (event.key === 'Enter' && rename.trim()) void apply();
                        if (event.key === 'Escape') setConfirm(null);
                      }}
                    />
                  ) : (
                    <span className="flex-1">
                      {t(
                        row.projectKind === 'dub' && hasStagedInputs
                          ? 'projectActions.open_discard_inputs'
                          : 'projectActions.open',
                        { name: row.name },
                      )}
                    </span>
                  )}
                  <Button
                    variant="default"
                    disabled={locked || (confirm.action === 'rename' && !rename.trim())}
                    onClick={() => void apply()}
                  >
                    {t(confirm.action === 'rename' ? 'sidebar.rename_save' : 'common.confirm')}
                  </Button>
                  <Button variant="ghost" disabled={busy} onClick={() => setConfirm(null)}>
                    {t('common.cancel')}
                  </Button>
                </div>
              )}
            </article>
          );
        };
        return view === 'grid' ? (
          <VirtualGrid
            items={visible}
            scrollRef={scrollRef}
            getKey={(row) => row.key}
            estimateRowSize={190}
            renderCard={renderRow}
          />
        ) : (
          <VirtualList
            items={visible}
            scrollRef={scrollRef}
            getKey={(row) => row.key}
            estimateSize={90}
            rowClassName="pb-2"
            renderRow={renderRow}
          />
        );
      })()}
    </div>
  );
}
