import { LoadFailed } from '@/components/load-failed';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate } from '@tanstack/react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArrowUpRightIcon, FilmIcon, SearchIcon, Trash2Icon } from 'lucide-react';
import { Input } from '@/components/ui/input';
import { VirtualList } from '@/components/virtual-list';
import { Button } from '@/components/ui/button';
import { apiJson, describeError } from '@/lib/api/client';
import { cn } from '@/lib/utils';
import { formatRelative } from '../clone/format';
import { longformSession, useLongformSession } from '../longform/longform-session';
import type { DubProject } from '../projects/project-format';
import { detachDubProject, dubSession, openDubProject, useDubSession } from './dub-session';
import { dubInputSelection, dubProjectOpening, useHasStagedDubInputs } from './dub-input-selection';
import { DubSaveProject } from './dub-save-project';

const SEARCH_ABOVE = 8;

interface Row {
  id: string;
  name: string;
  updatedAt: number | string | undefined;
}

/**
 * Saved dub projects, in the Dub pane: the same projects the Projects page lists,
 * newest first. Confirming a selection opens it in place; the footer links to the whole library.
 */
export function DubProjects({
  active = true,
  onOpened,
  showSave = true,
}: {
  active?: boolean;
  onOpened?: () => void;
  /** The save form on top; the title bar keeps it under the project's own dropdown. */
  showSave?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const hasStagedInputs = useHasStagedDubInputs();
  const navigate = useNavigate();
  const client = useQueryClient();
  const [deleting, setDeleting] = useState<Row | null>(null);
  const [deletingBusy, setDeletingBusy] = useState(false);
  const deletePending = useRef(false);
  const cancelDelete = useRef<HTMLButtonElement>(null);
  const dub = useDubSession();
  const longform = useLongformSession();
  const [search, setSearch] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [opening, setOpeningState] = useState<string | null>(null);
  const setOpening = (id: string | null) => {
    setOpeningState(id);
    dubProjectOpening.setState(() => id !== null);
  };
  useEffect(() => () => dubProjectOpening.setState(() => false), []);
  const [confirmation, setConfirmation] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  const activeRef = useRef(active);
  activeRef.current = active;
  useLayoutEffect(() => {
    if (!active) {
      request.current?.abort();
      request.current = null;
      setOpening(null);
      setConfirmation(null);
      if (!deletePending.current) setDeleting(null);
    }
  }, [active]);
  useEffect(
    () => () => {
      request.current?.abort();
      request.current = null;
    },
    [],
  );
  const query = useQuery({
    queryKey: ['projects'],
    queryFn: ({ signal }) => apiJson<DubProject[]>('/projects', { signal }),
  });
  const rows = useMemo<Row[]>(
    () =>
      (query.data ?? [])
        .map((p) => ({ id: p.id, name: p.name, updatedAt: p.updated_at }))
        .sort((a, b) => stamp(b.updatedAt) - stamp(a.updatedAt)),
    [query.data],
  );
  const shown = useMemo(() => {
    const needle = search.trim().toLocaleLowerCase();
    return needle ? rows.filter((row) => row.name.toLocaleLowerCase().includes(needle)) : rows;
  }, [rows, search]);
  const listRef = useRef<HTMLDivElement>(null);
  const activeId = dub.project?.id;
  // Opening replaces the working project, so it waits while a dub or render is running.
  const locked =
    !!longform.active || !!dub.recovery || !['idle', 'editing', 'done'].includes(dub.phase);

  const remove = async () => {
    if (!deleting || locked || opening || request.current || deletePending.current || !active)
      return;
    const row = deleting;
    deletePending.current = true;
    setDeletingBusy(true);
    setError(null);
    try {
      await apiJson('/projects/' + encodeURIComponent(row.id), { method: 'DELETE' });
      detachDubProject(row.id);
      client.setQueryData<DubProject[]>(['projects'], (current) =>
        (current || []).filter((project) => project.id !== row.id),
      );
      await client.invalidateQueries({ queryKey: ['projects'] });
      setDeleting(null);
    } catch (failure) {
      setError(describeError(failure));
    } finally {
      deletePending.current = false;
      setDeletingBusy(false);
      // The pane went inactive mid-request: its effect left the dialog for
      // this settlement to close (retry stays available on an active pane).
      if (!activeRef.current) setDeleting(null);
    }
  };

  const open = async (id: string) => {
    if (!active || locked || request.current) return;
    const snapshot = dubSession.state;
    const selectedInputs = dubInputSelection.state;
    const controller = new AbortController();
    request.current = controller;
    setOpening(id);
    setError(null);
    try {
      const project = await apiJson<DubProject>('/projects/' + encodeURIComponent(id), {
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      if (longformSession.state.active) {
        throw new Error(t('sidebarTools.wait'));
      }
      if (dubSession.state !== snapshot || dubInputSelection.state !== selectedInputs) {
        throw new Error(t('projects.draft_changed'));
      }
      if (!openDubProject(project)) {
        throw new Error(t('sidebarTools.wait'));
      }
      setConfirmation(null);
      onOpened?.();
      await navigate({ to: '/dub' });
    } catch (failure) {
      if (!controller.signal.aborted) setError(describeError(failure));
    } finally {
      if (request.current === controller) {
        request.current = null;
        setOpening(null);
      }
    }
  };

  return (
    <div data-slot="dub-projects" className="flex min-h-0 flex-1 flex-col">
      {showSave && <DubSaveProject />}
      {rows.length > SEARCH_ABOVE && (
        <div className={cn('shrink-0 px-2 pb-1', !showSave && 'pt-2')}>
          <div className="relative">
            <SearchIcon
              aria-hidden="true"
              className="pointer-events-none absolute start-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground"
            />
            <Input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              aria-label={t('preferences.search')}
              placeholder={t('preferences.search')}
              className="h-8 ps-8 text-xs"
            />
          </div>
        </div>
      )}
      <div
        ref={listRef}
        className={cn(
          'studio-scrollbar min-h-0 flex-1 overflow-y-auto p-1.5',
          showSave && 'border-t border-border/45',
        )}
      >
        <VirtualList
          items={shown}
          scrollRef={listRef}
          getKey={(row) => row.id}
          activeKey={activeId}
          estimateSize={44}
          rowClassName="pb-0.5"
          renderRow={(row) => {
            const active = row.id === activeId;
            const when = formatRelative(row.updatedAt, i18n.language);
            return (
              <>
                <div className="group/row relative flex items-center">
                  <button
                    type="button"
                    disabled={opening !== null || deletingBusy || locked}
                    aria-busy={opening === row.id}
                    aria-current={active ? 'true' : undefined}
                    onClick={() => setConfirmation(row.id)}
                    className={cn(
                      'flex w-full min-w-0 items-center gap-2.5 rounded-md py-1.5 ps-1.5 pe-9 text-start outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50',
                      active
                        ? 'bg-accent text-foreground'
                        : 'text-foreground/85 hover:bg-accent/50 hover:text-foreground',
                    )}
                  >
                    <span
                      aria-hidden="true"
                      className={cn(
                        'grid size-7 shrink-0 place-items-center rounded-md',
                        active ? 'bg-primary/15 text-primary' : 'bg-muted/60 text-muted-foreground',
                      )}
                    >
                      <FilmIcon className="size-3.5" />
                    </span>
                    <span className="flex min-w-0 flex-1 flex-col leading-tight">
                      <span className="truncate text-[13px] font-medium" title={row.name}>
                        {row.name}
                      </span>
                      {when && (
                        <span className="truncate text-[11px] text-muted-foreground">{when}</span>
                      )}
                    </span>
                  </button>
                  {/* Shown on hover or focus, so names get the row's full width. */}
                  <Button
                    size="icon-xs"
                    variant="ghost"
                    className="absolute end-1.5 text-muted-foreground opacity-0 group-focus-within/row:opacity-100 group-hover/row:opacity-100 hover:text-destructive focus-visible:opacity-100"
                    aria-label={t('common.delete') + ' ' + row.name}
                    disabled={locked || opening !== null || deletingBusy}
                    onClick={() => {
                      setConfirmation(null);
                      setError(null);
                      setDeleting(row);
                    }}
                  >
                    <Trash2Icon className="size-3.5" />
                  </Button>
                </div>
                {confirmation === row.id && (
                  <div className="mx-1 mt-1 space-y-2 rounded-md bg-muted/40 p-2 text-xs">
                    <p>
                      {t(
                        hasStagedInputs
                          ? 'projectActions.open_discard_inputs'
                          : 'projectActions.open',
                        {
                          name: row.name,
                        },
                      )}
                    </p>
                    <div className="flex gap-2">
                      <Button
                        size="sm"
                        disabled={locked || opening !== null}
                        onClick={() => void open(row.id)}
                      >
                        {t('common.confirm')}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={opening !== null}
                        onClick={() => setConfirmation(null)}
                      >
                        {t('common.cancel')}
                      </Button>
                    </div>
                  </div>
                )}
              </>
            );
          }}
        />
        {!query.isPending && !query.isError && !shown.length && (
          <p className="px-2 py-6 text-center text-xs text-muted-foreground">
            {rows.length ? t('projects.no_matches', { query: search.trim() }) : t('projects.empty')}
          </p>
        )}
        {query.isError && (
          <div className="px-2 py-3">
            <LoadFailed retry={() => void query.refetch()} />
          </div>
        )}
      </div>
      {error && (
        <p role="alert" className="shrink-0 px-3 pb-1 text-xs text-destructive">
          {error}
        </p>
      )}
      <Dialog
        open={Boolean(deleting)}
        onOpenChange={(open) => {
          if (!open && !deletePending.current) setDeleting(null);
        }}
      >
        <DialogContent initialFocus={cancelDelete}>
          <DialogHeader>
            <DialogTitle>{t('common.delete') + ' ' + (deleting?.name || '')}</DialogTitle>
            <DialogDescription>{t('projectActions.delete_hint')}</DialogDescription>
          </DialogHeader>
          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
          <DialogFooter>
            <Button
              ref={cancelDelete}
              variant="outline"
              disabled={deletingBusy}
              onClick={() => setDeleting(null)}
            >
              {t('common.cancel')}
            </Button>
            <Button
              variant="destructive"
              disabled={locked || deletingBusy}
              onClick={() => void remove()}
            >
              {t(deletingBusy ? 'common.loading' : 'common.delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <div className="flex h-9 shrink-0 items-center gap-1 border-t border-border/45 px-1.5">
        <Link
          to="/projects"
          className="flex h-7 items-center gap-1.5 rounded-md px-2 text-xs text-muted-foreground outline-none transition-colors hover:bg-accent/50 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
        >
          {t('projects.title')}
          <ArrowUpRightIcon aria-hidden="true" className="size-3.5" />
        </Link>
      </div>
    </div>
  );
}

function stamp(value: number | string | undefined): number {
  if (!value) return 0;
  if (typeof value === 'number') return value < 1e12 ? value * 1000 : value;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? 0 : parsed;
}
