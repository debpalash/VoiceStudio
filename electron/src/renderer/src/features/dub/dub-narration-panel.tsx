import { DubScriptComparison } from './dub-script-comparison';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { CombineIcon, DownloadIcon, LayersIcon, Undo2Icon } from 'lucide-react';
import { DubInfoTip, DubTip } from './dub-info-tip';
import { Button } from '@/components/ui/button';
import { saveNativeData } from '@/lib/native-save';
import { getBridge } from '@/components/bridge';
import { describeError } from '@/lib/api/client';
import { dubGuideState } from './dub-project-guide';
import { compareNarration, narrationFile } from './dub-narration';
import {
  setDubNarrationEnabled,
  restoreDubNarrationWindows,
  setDubProduction,
  type DubSession,
} from './dub-session';
import { revokeObjectUrl } from '@/lib/audio/object-url';

export function useDubNarrationDisclosure(projectKey: string | null) {
  const [keepOpenFor, setKeepOpenFor] = useState<string>();
  useEffect(() => {
    setKeepOpenFor((current) => (current === projectKey ? current : undefined));
  }, [projectKey]);
  return {
    keepOpen: keepOpenFor === projectKey,
    setKeepOpen: (open: boolean) => setKeepOpenFor(open ? (projectKey ?? undefined) : undefined),
  };
}

export function DubNarrationPanel({
  session,
  code,
  disabled,
  onLocate,
  onUseCaptions,
  disclosure,
}: {
  onLocate?: (id: string) => void;
  onUseCaptions?: () => void;
  session: DubSession;
  code?: string;
  disabled: boolean;
  disclosure: ReturnType<typeof useDubNarrationDisclosure>;
}) {
  const { t } = useTranslation();
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<{ path: string; code?: string }>();
  const prepareRef = useRef<HTMLButtonElement>(null);
  // A saved path belongs to one language of one project.
  const savedPath = saved && saved.code === code ? saved.path : '';
  const saveScope = useRef(0);
  useLayoutEffect(() => {
    setSaved(undefined);
    return () => {
      saveScope.current += 1;
    };
  }, [session.jobId, session.playbackDraftId]);
  if (!session.jobId || (!session.segments.length && !session.narration?.enabled)) return null;
  const active = Boolean(session.narration?.enabled),
    captions = session.narration?.captions || session.segments;
  const guide = dubGuideState(session, code);
  const canPrepare = guide.textReady;
  const narrationOpen = Boolean(session.narrationWanted || active) && !guide.audioReady;
  const maxDrift = Math.max(0, ...session.segments.map((b) => b.fit_status?.drift_s || 0));
  const overrun = Math.max(
    0,
    ...session.segments.map((b) => (b.fit_status?.placed_end || 0) - (session.duration || 0)),
  );
  const download = async () => {
    if (!session.narration) return;
    const scope = saveScope.current;
    const currentDraft = () => saveScope.current === scope;
    setSaving(true);
    setError('');
    try {
      const data = narrationFile({ ...session.narration, blocks: session.segments });
      const name =
        (session.filename.replace(/\.[^.]+$/, '') || 'narration') +
        '.' +
        session.narration.language +
        '.dub.json';
      if (getBridge()) {
        const result = await saveNativeData({
          suggestedName: name,
          data: new TextEncoder().encode(data),
        });
        if (result && !result.canceled && result.path && currentDraft())
          setSaved({ path: result.path, code });
      } else {
        const url = URL.createObjectURL(new Blob([data], { type: 'application/json' }));
        const link = document.createElement('a');
        link.href = url;
        link.download = name;
        link.click();
        setTimeout(() => revokeObjectUrl(url), 30000);
      }
    } catch (error) {
      if (currentDraft()) setError(describeError(error));
    } finally {
      if (currentDraft()) setSaving(false);
    }
  };
  return (
    <details
      open={disclosure.keepOpen || narrationOpen}
      onToggle={(event) => {
        if (!event.currentTarget.open && disclosure.keepOpen) disclosure.setKeepOpen(false);
      }}
      data-slot="dub-narration"
      className="shrink-0 space-y-2 border-b bg-muted/15 px-4 py-3"
    >
      <summary className="flex cursor-pointer items-center gap-2 text-sm font-medium">
        <LayersIcon className="size-4" />
        {t(
          session.narrationWanted || active ? 'dub.flow_voice_script' : 'dub.narration_merge_title',
        )}
        <DubInfoTip text={t(active ? 'dub.narration_active_hint' : 'dub.narration_intro')} />
      </summary>
      {active && compareNarration(captions, session.segments).some((row) => !row.matches) && (
        <div role="alert" className="space-y-2 text-xs text-destructive">
          <p>{t('dub.compare_mismatch')}</p>
          <Button
            size="xs"
            variant="outline"
            disabled={disabled}
            onClick={() => restoreDubNarrationWindows()}
          >
            {t('dub.restore_srt_times')}
          </Button>
        </div>
      )}
      {active && (
        <p className="text-xs font-medium text-primary">
          {t('dub.narration_counts', {
            blocks: session.segments.length,
            captions: captions.length,
          })}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <DubScriptComparison
          captions={captions}
          blocks={active ? session.segments : []}
          onLocate={onLocate}
        />
        {(() => {
          const prepare = (
            <Button
              ref={prepareRef}
              size="xs"
              variant={active ? 'outline' : 'secondary'}
              disabled={disabled || (!active && !canPrepare)}
              onClick={() => {
                if (setDubNarrationEnabled(!active) && active) {
                  disclosure.setKeepOpen(true);
                  onUseCaptions?.();
                }
              }}
            >
              {active ? <Undo2Icon /> : <CombineIcon />}
              {t(active ? 'dub.narration_use_captions' : 'dub.narration_prepare')}
            </Button>
          );
          // A disabled button takes no hover or focus, so the reason it is
          // unavailable sits on a focusable wrapper.
          return !active && !canPrepare ? (
            <DubTip text={t('dub.narration_need_text')}>
              <span
                tabIndex={0}
                aria-label={t('dub.narration_need_text')}
                className="inline-flex rounded-md outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {prepare}
              </span>
            </DubTip>
          ) : (
            prepare
          );
        })()}
        {!active && session.narrationWanted && (
          <Button
            size="xs"
            variant="outline"
            disabled={disabled}
            onClick={() => {
              setDubProduction({ narrationWanted: false });
              disclosure.setKeepOpen(true);
              onUseCaptions?.();
              // This button unmounts; hand focus to the Prepare button.
              queueMicrotask(() => prepareRef.current?.focus());
            }}
          >
            <Undo2Icon />
            {t('dub.narration_use_captions')}
          </Button>
        )}
        {active && (
          <Button
            size="xs"
            variant="outline"
            disabled={disabled || saving}
            onClick={() => void download()}
          >
            <DownloadIcon />
            {t('dub.narration_save')}
          </Button>
        )}
      </div>
      {active && (
        <details className="text-xs">
          <summary className="cursor-pointer">{t('dub.narration_original_captions')}</summary>
          <div className="mt-2 max-h-32 overflow-auto space-y-1">
            {captions.map((cue, index) => (
              <p key={cue.id}>
                <span className="text-muted-foreground">
                  {index + 1} · {cue.start.toFixed(2)}–{cue.end.toFixed(2)}{' '}
                </span>
                {cue.text}
              </p>
            ))}
          </div>
        </details>
      )}
      {active && maxDrift > 1 && (
        <p className="text-xs text-warning">
          {t('dub.narration_drift', { seconds: maxDrift.toFixed(1) })}
        </p>
      )}
      {active && overrun > 0.1 && (
        <p className="text-xs text-warning">
          {t('dub.narration_overrun', { seconds: overrun.toFixed(1) })}
        </p>
      )}
      {savedPath && (
        <div role="status" className="space-y-1 text-xs">
          <p>{t('dub.export_saved')}</p>
          <p className="break-all select-text">{savedPath}</p>
          <Button
            size="xs"
            variant="outline"
            onClick={() =>
              void getBridge()
                ?.files.revealPath(savedPath)
                .catch((error) => setError(describeError(error)))
            }
          >
            {t('dub.export_show_folder')}
          </Button>
        </div>
      )}
      {error && (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      )}
    </details>
  );
}
