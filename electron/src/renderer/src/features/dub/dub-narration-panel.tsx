import { DubScriptComparison } from './dub-script-comparison';
import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { DownloadIcon, FolderOpenIcon, LayersIcon, Undo2Icon } from 'lucide-react';
import { Switch } from '@/components/ui/switch';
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

export function DubNarrationPanel({
  session,
  code,
  disabled,
  onLocate,
  onUseCaptions,
}: {
  onLocate?: (id: string) => void;
  onUseCaptions?: () => void;
  session: DubSession;
  code?: string;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<{ path: string; code?: string }>();
  const switchRef = useRef<HTMLButtonElement>(null);
  const labelId = useId();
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
  const toggle = (on: boolean) => {
    // Returning to subtitles hands the user back to the cue controls.
    if (setDubNarrationEnabled(on) && !on) onUseCaptions?.();
  };
  const unavailable = !active && !canPrepare;
  const control = (
    <Switch
      ref={switchRef}
      aria-labelledby={labelId}
      checked={active}
      disabled={disabled || unavailable}
      onCheckedChange={toggle}
    />
  );
  const iconButton = (label: string, icon: ReactNode, onClick: () => void, off = false) => (
    <DubTip text={label}>
      <Button
        size="icon-xs"
        variant="ghost"
        aria-label={label}
        disabled={disabled || off}
        onClick={onClick}
      >
        {icon}
      </Button>
    </DubTip>
  );
  // One always-visible row: a single on/off choice does not need an accordion.
  return (
    <section
      data-slot="dub-narration"
      className="@container/narration shrink-0 space-y-2 border-b bg-muted/15 px-4 py-2"
    >
      <div className="flex min-h-8 items-center gap-2">
        <LayersIcon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
        {/* The title wraps to two lines rather than cutting off in a narrow sidebar. */}
        <span
          id={labelId}
          className="line-clamp-2 min-w-0 text-sm font-medium leading-tight @max-[16rem]/narration:text-xs"
        >
          {t(
            session.narrationWanted || active
              ? 'dub.flow_voice_script'
              : 'dub.narration_merge_title',
          )}
        </span>
        <DubInfoTip text={t(active ? 'dub.narration_active_hint' : 'dub.narration_intro')} />
        <div className="ml-auto flex shrink-0 items-center gap-1">
          <DubScriptComparison
            captions={captions}
            blocks={active ? session.segments : []}
            onLocate={onLocate}
          />
          {active &&
            iconButton(t('dub.narration_save'), <DownloadIcon />, () => void download(), saving)}
          {!active &&
            session.narrationWanted &&
            iconButton(t('dub.narration_use_captions'), <Undo2Icon />, () => {
              setDubProduction({ narrationWanted: false });
              onUseCaptions?.();
              // This button unmounts; hand focus to the switch.
              queueMicrotask(() => switchRef.current?.focus());
            })}
          {unavailable ? (
            // A disabled switch takes no hover or focus, so the reason it is
            // unavailable sits on a focusable wrapper.
            <DubTip text={t('dub.narration_need_text')}>
              <span
                tabIndex={0}
                aria-label={t('dub.narration_need_text')}
                className="inline-flex rounded-full outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {control}
              </span>
            </DubTip>
          ) : (
            control
          )}
        </div>
      </div>
      {active && compareNarration(captions, session.segments).some((row) => !row.matches) && (
        <div role="alert" className="flex items-center gap-2 text-xs text-destructive">
          <span className="min-w-0 flex-1">{t('dub.compare_mismatch')}</span>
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
        <div role="status" className="flex min-w-0 items-center gap-2 text-xs">
          <span className="min-w-0 flex-1 truncate select-text" title={savedPath}>
            {t('dub.export_saved')} · {savedPath}
          </span>
          {iconButton(
            t('dub.export_show_folder'),
            <FolderOpenIcon />,
            () =>
              void getBridge()
                ?.files.revealPath(savedPath)
                .catch((error) => setError(describeError(error))),
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      )}
    </section>
  );
}
