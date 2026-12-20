import { useQuery } from '@tanstack/react-query';
import { PlayIcon, RotateCcwIcon, ShieldCheckIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { SetUpLink } from '@/components/engine-notice';
import { InstallSttButton } from '@/components/install-stt-button';
import { formatClock } from '@/components/media-clock';
import { Switch } from '@/components/ui/switch';
import { apiJson } from '@/lib/api/client';
import type { AudiobookRenderChapter, Verification } from './longform-session';
import { SettingRow } from './setting-row';

function LocalRecognizer({ remote }: { remote: boolean }) {
  const { t } = useTranslation();
  const readiness = useQuery({
    queryKey: ['transcription-readiness', 'accurate'],
    enabled: !remote,
    queryFn: ({ signal }) =>
      apiJson<{ ready: boolean; missing?: { missing_repo_id?: string; reason?: string } | null }>(
        '/dictation/readiness?purpose=transcribe',
        { signal },
      ),
    refetchInterval: (query) => (query.state.data?.ready === false ? 15000 : false),
  });
  const missing = readiness.data?.missing;
  if (!remote && readiness.data?.ready !== false && !readiness.isError) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
      {t('engineSidebar.localShort')} · {t('sidebarTools.asr')}
      {remote || readiness.isError || missing?.reason === 'manual_install' ? (
        <SetUpLink family="asr" />
      ) : (
        <InstallSttButton
          key={missing?.missing_repo_id}
          repoId={missing?.missing_repo_id}
          onReady={() => void readiness.refetch()}
        />
      )}
    </div>
  );
}

export function NarrationSettings({
  mode,
  onChange,
  disabled,
  remote,
}: {
  mode: Verification;
  onChange: (value: Verification) => void;
  disabled: boolean;
  remote: boolean;
}) {
  const { t } = useTranslation();
  const enabled = mode !== 'off';
  return (
    <div className="space-y-1">
      <SettingRow wide icon={ShieldCheckIcon} label={t('audiobook.check_narration')}>
        <Switch
          size="sm"
          aria-label={t('audiobook.check_narration')}
          disabled={disabled}
          checked={enabled}
          onCheckedChange={(on) => onChange(on ? 'check' : 'off')}
        />
      </SettingRow>
      {enabled && (
        <>
          <SettingRow wide icon={RotateCcwIcon} label={t('audiobook.retry_mismatch')}>
            <Switch
              size="sm"
              aria-label={t('audiobook.retry_mismatch')}
              disabled={disabled}
              checked={mode === 'retake'}
              onCheckedChange={(on) => onChange(on ? 'retake' : 'check')}
            />
          </SettingRow>
          <LocalRecognizer remote={remote} />
        </>
      )}
    </div>
  );
}

function readReport(value: unknown) {
  if (!value || typeof value !== 'object') return;
  const { checked, flagged, skipped, replaced, examples } = value as Record<string, unknown>;
  const count = (n: unknown): n is number =>
    typeof n === 'number' && Number.isSafeInteger(n) && n >= 0;
  if (
    !count(checked) ||
    !count(flagged) ||
    !count(skipped) ||
    !count(replaced) ||
    flagged > checked ||
    replaced > checked
  )
    return;
  return {
    checked,
    flagged,
    skipped,
    replaced,
    examples: Array.isArray(examples)
      ? examples
          .slice(0, 8)
          .filter(
            (e) =>
              typeof e?.expected === 'string' &&
              typeof e.heard === 'string' &&
              Number.isFinite(e.start_s) &&
              e.start_s >= 0,
          )
      : [],
  };
}

export function NarrationReview({
  chapters,
  onPlay,
}: {
  chapters: AudiobookRenderChapter[];
  onPlay: (seconds: number) => void;
}) {
  const { t } = useTranslation();
  let offset = 0;
  const rows = chapters.flatMap((chapter) => {
    const start = offset;
    offset += chapter.duration_ms != null ? chapter.duration_ms / 1000 : (chapter.duration_s ?? 0);
    const report = readReport(chapter.verification);
    return report ? [{ ...report, start, title: chapter.title }] : [];
  });
  if (!rows.some((r) => r.checked || r.skipped)) return null;
  const total = rows.reduce((n, r) => n + r.checked, 0);
  const flagged = rows.reduce((n, r) => n + r.flagged, 0);
  const skipped = rows.reduce((n, r) => n + r.skipped, 0);
  const replaced = rows.reduce((n, r) => n + r.replaced, 0);
  return (
    <details className="rounded-lg bg-muted/40 p-2 text-xs">
      <summary className="cursor-pointer">
        {total > 0 &&
          (flagged || skipped || rows.length !== chapters.length
            ? t('dub.qc_result', { flagged, total })
            : t('dub.qc_clean', { total }))}
        {replaced > 0 && (
          <span>
            {' '}
            · {t('audiobook.retaken')} {replaced}
          </span>
        )}
        {skipped > 0 && (
          <span>
            {total > 0 && ' · '}
            {t('audiobook.skipped')} {skipped}
          </span>
        )}
      </summary>
      <div className="mt-2 max-h-56 space-y-2 overflow-auto wrap-anywhere">
        {rows.map((row, i) => (
          <div key={i}>
            <div className="font-medium">
              {row.title}
              {row.checked > 0 && (
                <>
                  {' '}
                  ·{' '}
                  {row.flagged
                    ? t('dub.qc_result', { flagged: row.flagged, total: row.checked })
                    : t('dub.qc_clean', { total: row.checked })}
                </>
              )}
              {row.skipped > 0 && (
                <>
                  {' '}
                  · {t('audiobook.skipped')} {row.skipped}
                </>
              )}
            </div>
            {row.examples.map((e, j) => (
              <div key={j} className="mt-1 border-l-2 border-primary/50 pl-2">
                <button
                  type="button"
                  className="inline-flex items-center gap-1 rounded px-1 py-0.5 font-mono text-primary hover:bg-muted"
                  onClick={() => onPlay(row.start + e.start_s)}
                >
                  <PlayIcon className="size-3" aria-hidden="true" />
                  <span className="sr-only">{t('player.play')} </span>
                  {formatClock(row.start + e.start_s)}
                </button>
                <div>
                  <span className="text-muted-foreground">{t('audiobook.script')} · </span>
                  {e.expected}
                </div>
                <div>
                  <span className="text-muted-foreground">{t('convert.transcript')} · </span>
                  {e.heard || '—'}
                </div>
              </div>
            ))}
          </div>
        ))}
      </div>
    </details>
  );
}
