import { useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import {
  AlertTriangleIcon,
  ChevronUpIcon,
  DownloadIcon,
  ExternalLinkIcon,
  PawPrintIcon,
  RotateCwIcon,
  XIcon,
} from 'lucide-react';
import { Dialog as DialogPrimitive } from '@base-ui/react/dialog';
import './update-drawer.css';
import { Button } from '@/components/ui/button';
import { MarkdownLite } from '@/components/markdown-lite';
import { useThrottledUpdate, useUpdateState } from '@/hooks/use-update-state';
import { primaryUpdateAction, runUpdateAction, type UpdateAction } from '@/lib/update-actions';
import { formatBytes, updateErrorTitleKey } from '@/lib/update-format';
import { splitRoundedMinutes } from '@shared/utils/timeFormat';
import { cn } from '@/lib/utils';
import type { UpdateState } from '../../../../preload/index.d';

/** Release notes beyond this are cut at a line; the full notes are one click away. */
export const NOTES_LIMIT = 1_200;

export function capNotes(notes: string, limit = NOTES_LIMIT): string {
  if (notes.length <= limit) return notes;
  const cut = notes.lastIndexOf('\n', limit);
  return `${notes.slice(0, cut > limit / 2 ? cut : limit).trimEnd()}\n\n…`;
}

/** The pill shows only while an update needs attention; "Later" hides its version. */
export function updatePillVisible(state: UpdateState | null): state is UpdateState {
  if (!state) return false;
  if (state.status === 'downloading' || state.status === 'error') return true;
  if (state.status === 'available' || state.status === 'downloaded')
    return !state.availableVersion || state.dismissedVersion !== state.availableVersion;
  return false;
}

function formatEta(seconds: number): string {
  const { minutes, seconds: remainder } = splitRoundedMinutes(seconds);
  return `${minutes}:${String(remainder).padStart(2, '0')}`;
}

function ProgressRing({ pct }: { pct: number }) {
  const circumference = 2 * Math.PI * 6;
  return (
    <svg viewBox="0 0 16 16" className="size-3.5 -rotate-90" aria-hidden="true">
      <circle cx="8" cy="8" r="6" fill="none" strokeWidth="2" className="stroke-muted" />
      <circle
        cx="8"
        cy="8"
        r="6"
        fill="none"
        strokeWidth="2"
        strokeLinecap="round"
        className="stroke-primary transition-[stroke-dashoffset] duration-300 motion-reduce:transition-none"
        strokeDasharray={circumference}
        strokeDashoffset={circumference * (1 - Math.max(0, Math.min(100, pct)) / 100)}
      />
    </svg>
  );
}

type DrawerView = 'expanded' | 'docked' | 'closed';

/** Setup surfaces each new release immediately. The workspace pill opens it on demand. */
export function UpdatePill({ setup = false }: { setup?: boolean }) {
  const { t } = useTranslation();
  const state = useThrottledUpdate(useUpdateState());
  const [choice, setChoice] = useState<{ version?: string; view: DrawerView } | null>(null);
  if (!updatePillVisible(state)) return null;

  const version = state.availableVersion;
  const choiceForRelease = choice && choice.version === version ? choice.view : undefined;
  const view =
    choiceForRelease ??
    (setup && version && state.dismissedVersion !== version ? 'expanded' : 'closed');
  const setView = (view: DrawerView) => setChoice({ version, view });
  const primary = primaryUpdateAction(state);
  const pct = Math.round(state.progress);
  const act = (action: UpdateAction) => {
    if (action !== 'retry' && action !== 'download') setView('closed');
    void runUpdateAction(action, state, t);
  };
  const label =
    state.status === 'downloading'
      ? t('update.downloading', { pct })
      : state.status === 'downloaded'
        ? setup
          ? t('update.prompt_ready')
          : t('update.ready', { version: state.availableVersion ?? '' })
        : state.status === 'error'
          ? t(updateErrorTitleKey(state), { version: state.availableVersion ?? '' })
          : t(setup ? 'update.prompt_available' : 'update.available', {
              version: state.availableVersion ?? '',
            });
  const detail =
    state.status === 'downloading' && state.totalBytes
      ? t('update.download_detail', {
          downloaded: formatBytes(state.transferredBytes || 0),
          total: formatBytes(state.totalBytes),
          speed: state.bytesPerSecond ? formatBytes(state.bytesPerSecond) : '—',
          eta: state.etaSeconds === undefined ? '—' : formatEta(state.etaSeconds),
        })
      : null;

  return (
    <DialogPrimitive.Root
      modal={false}
      open={view === 'expanded'}
      onOpenChange={(open, { reason }) => {
        if (open) setView('expanded');
        else if (reason === 'outside-press' || reason === 'focus-out') setView('docked');
        else setView('closed');
      }}
    >
      <DialogPrimitive.Trigger
        render={
          <Button
            variant="ghost"
            size="sm"
            data-slot="update-pill"
            data-status={state.status}
            className={cn(
              'app-no-drag h-7 shrink-0 gap-1 rounded-full px-2 text-xs',
              state.status === 'error'
                ? 'text-destructive hover:text-destructive'
                : 'text-primary hover:text-primary',
            )}
            aria-label={label}
            title={label}
          />
        }
      >
        {state.status === 'downloading' ? (
          <>
            <ProgressRing pct={pct} />
            <span className="tabular-nums">{pct}%</span>
          </>
        ) : state.status === 'downloaded' ? (
          <>
            <RotateCwIcon />
            <span>{t('update.pill_restart')}</span>
          </>
        ) : state.status === 'error' ? (
          <>
            <AlertTriangleIcon />
            <span>{t('update.retry')}</span>
          </>
        ) : (
          <>
            <DownloadIcon />
            <span>{t('update.pill_update')}</span>
          </>
        )}
      </DialogPrimitive.Trigger>
      {view === 'docked' &&
        createPortal(
          <button
            type="button"
            data-testid="update-dock"
            aria-haspopup="dialog"
            aria-expanded={false}
            className="update-dock app-no-drag fixed inset-x-0 bottom-0 z-30 flex w-full items-center justify-center gap-2 border-t border-border bg-popover px-4 text-sm text-popover-foreground hover:bg-accent focus-visible:outline-ring"
            onClick={() => setView('expanded')}
          >
            <PawPrintIcon aria-hidden="true" className="size-4 shrink-0 text-primary" />
            <span className="truncate">{label}</span>
            <ChevronUpIcon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
          </button>,
          document.body,
        )}
      <DialogPrimitive.Portal>
        <DialogPrimitive.Popup
          initialFocus={choiceForRelease === 'expanded'}
          finalFocus={view !== 'docked'}
          className="update-drawer app-no-drag fixed inset-x-0 bottom-0 z-40 mx-auto flex max-h-[85dvh] w-full max-w-lg flex-col overflow-hidden rounded-t-3xl border border-b-0 border-border bg-popover text-popover-foreground shadow-2xl outline-none"
          data-testid={setup ? 'setup-update-notice' : undefined}
        >
          <div className="flex shrink-0 items-center gap-3 px-5 pt-5 sm:px-6">
            <span
              aria-hidden="true"
              className="flex size-11 shrink-0 items-center justify-center rounded-2xl bg-primary/12 text-primary"
            >
              <PawPrintIcon className="update-drawer-paw size-6" />
            </span>
            <div className="min-w-0 flex-1">
              <DialogPrimitive.Title className="text-base font-semibold leading-snug">
                {label}
              </DialogPrimitive.Title>
              <p dir="ltr" className="mt-1 text-start text-xs text-muted-foreground tabular-nums">
                v{state.currentVersion}
                {state.availableVersion && ` → v${state.availableVersion}`}
              </p>
            </div>
            <DialogPrimitive.Close
              render={<Button size="icon-sm" variant="ghost" aria-label={t('common.close')} />}
            >
              <XIcon />
            </DialogPrimitive.Close>
          </div>
          <div className="min-h-0 space-y-3 overflow-y-auto overscroll-contain px-5 py-4 sm:px-6">
            {setup && state.status === 'available' && (
              <DialogPrimitive.Description className="text-sm leading-relaxed text-muted-foreground">
                {t('setup.update_first')}
              </DialogPrimitive.Description>
            )}
            {state.status === 'downloading' && (
              <div className="space-y-1.5">
                <div
                  role="progressbar"
                  aria-label={label}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={pct}
                  className="h-1.5 w-full overflow-hidden rounded-full bg-muted"
                >
                  <div
                    className="h-full rounded-full bg-primary transition-[width] duration-300 motion-reduce:transition-none"
                    style={{ width: `${pct}%` }}
                  />
                </div>
                {detail && (
                  <p className="text-[11px] text-muted-foreground tabular-nums">{detail}</p>
                )}
              </div>
            )}
            {state.status === 'downloaded' && (
              <p className="text-xs text-muted-foreground">
                {t(state.installOnQuit ? 'update.ready_hint_quit' : 'update.ready_hint_restart')}
              </p>
            )}
            {state.status === 'error' && state.error && (
              <details className="text-xs text-muted-foreground">
                <summary className="cursor-pointer">{t('common.more_info')}</summary>
                <p className="mt-1 break-words">{state.error}</p>
              </details>
            )}
            {state.notes && state.status !== 'error' && (
              <details className="text-sm">
                <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
                  {t('update.whats_new')}
                </summary>
                <MarkdownLite
                  text={capNotes(state.notes)}
                  className="mt-2 text-sm leading-relaxed text-muted-foreground"
                />
              </details>
            )}
          </div>
          <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 border-t border-border/60 px-5 pt-4 pb-2 sm:px-6">
            <button
              type="button"
              className="me-auto inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground hover:underline"
              onClick={() => act('manual')}
            >
              <ExternalLinkIcon className="size-3" aria-hidden="true" />
              {t(state.status === 'error' ? 'update.download_manually' : 'update.view_release')}
            </button>
            {state.status !== 'downloading' && (
              <Button size="sm" variant="ghost" onClick={() => act('later')}>
                {t('update.toast_later')}
              </Button>
            )}
            {primary === 'install' && (
              <Button size="sm" onClick={() => act('install')}>
                <RotateCwIcon />
                {t(setup ? 'update.restart' : 'update.pill_restart')}
              </Button>
            )}
            {primary === 'retry' && (
              <Button size="sm" onClick={() => act('retry')}>
                {t('update.retry')}
              </Button>
            )}
            {primary === 'download' && (
              <Button size="sm" onClick={() => act('download')}>
                <DownloadIcon />
                {t('update.download')}
              </Button>
            )}
          </div>
        </DialogPrimitive.Popup>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
