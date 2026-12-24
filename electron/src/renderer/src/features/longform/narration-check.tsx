import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { WaveformPlayer } from '@/components/waveform-player';
import { useQuery } from '@tanstack/react-query';
import { PlayIcon, RotateCcwIcon, ShieldCheckIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { SetUpLink } from '@/components/engine-notice';
import { SpeechToTextOff, useSpeechToTextOff } from '@/components/speech-to-text-off';
import { InstallSttButton } from '@/components/install-stt-button';
import { formatClock } from '@/components/media-clock';
import { Switch } from '@/components/ui/switch';
import { apiJson, apiPath } from '@/lib/api/client';
import type { AudiobookRenderChapter, TakeSelection, Verification } from './longform-session';
import { SettingRow } from './setting-row';

function LocalRecognizer({ remote }: { remote: boolean }) {
  const { t } = useTranslation();
  const readiness = useQuery({
    queryKey: ['transcription-readiness', 'narration'],
    enabled: !remote,
    queryFn: ({ signal }) =>
      apiJson<{ ready: boolean; missing?: { missing_repo_id?: string; reason?: string } | null }>(
        '/dictation/readiness?purpose=narration',
        { signal },
      ),
    refetchInterval: (query) => (query.state.data?.ready === false ? 15000 : false),
  });
  const missing = readiness.data?.missing;
  const off = useSpeechToTextOff();
  if (!remote && readiness.data?.ready !== false && !readiness.isError) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
      {t('engineSidebar.localShort')} · {t('sidebarTools.asr')}
      {off && !remote ? (
        <SpeechToTextOff onEnabled={() => void readiness.refetch()} />
      ) : remote ||
        readiness.isError ||
        missing?.reason === 'manual_install' ||
        missing?.reason === 'verification_failed' ||
        !missing?.missing_repo_id ||
        missing.missing_repo_id === 'unresolved-capture-fallback' ? (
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
              checked={mode === 'retake' || mode === 'review'}
              onCheckedChange={(on) => onChange(on ? 'retake' : 'check')}
            />
          </SettingRow>
          {(mode === 'retake' || mode === 'review') && (
            <SettingRow wide icon={PlayIcon} label={t('settings.review_mode')}>
              <Switch
                size="sm"
                aria-label={t('settings.review_mode')}
                disabled={disabled}
                checked={mode === 'review'}
                onCheckedChange={(on) => onChange(on ? 'review' : 'retake')}
              />
            </SettingRow>
          )}
          <LocalRecognizer remote={remote} />
        </>
      )}
    </div>
  );
}

function readReport(value: unknown) {
  if (!value || typeof value !== 'object') return;
  const { checked, flagged, skipped, replaced, examples, quality, voice_checked } = value as Record<
    string,
    unknown
  >;
  const count = (n: unknown): n is number =>
    typeof n === 'number' && Number.isSafeInteger(n) && n >= 0;
  if (
    !count(checked) ||
    !count(flagged) ||
    !count(skipped) ||
    !count(replaced) ||
    flagged > checked ||
    (checked > 0 && replaced > checked)
  )
    return;
  return {
    quality: count(quality) && quality <= 100 ? quality : undefined,
    voiceChecked: count(voice_checked) && voice_checked <= checked ? voice_checked : undefined,
    checked,
    flagged,
    skipped,
    replaced,
    examples: Array.isArray(examples)
      ? examples
          .slice(0, 8)
          .filter(
            (e) =>
              ((typeof e?.expected === 'string' && typeof e.heard === 'string') ||
                ((typeof e?.take === 'string' ||
                  (Array.isArray(e?.issues) && e.issues.length > 0) ||
                  (Array.isArray(e?.pitch_hz) &&
                    e.pitch_hz.length === 2 &&
                    e.pitch_hz.every((hz: unknown) => Number.isSafeInteger(hz)))) &&
                  e.expected === undefined &&
                  e.heard === undefined)) &&
              Number.isFinite(e.start_s) &&
              e.start_s >= 0,
          )
      : [],
  };
}

export function NarrationReview({
  chapters,
  onPlay,
  onApply,
  onPreview,
  disabled,
}: {
  onPreview?: () => void;
  onApply?: (takes: TakeSelection) => void;
  disabled?: boolean;
  chapters: AudiobookRenderChapter[];
  onPlay: (seconds: number) => void;
}) {
  const { t } = useTranslation();
  const complete = chapters.every(({ verification }) => {
    const source = (verification as { source?: unknown } | undefined)?.source;
    return typeof source === 'string' && /^[0-9a-f]{64}$/.test(source);
  });
  const [preview, setPreview] = useState('');
  const [selection, setSelection] = useState<TakeSelection>({});
  const count = Object.values(selection).reduce((sum, lines) => sum + Object.keys(lines).length, 0);
  let offset = 0;
  const rows = chapters.flatMap((chapter, chapterIndex) => {
    const start = offset;
    offset += chapter.duration_ms != null ? chapter.duration_ms / 1000 : (chapter.duration_s ?? 0);
    const report = readReport(chapter.verification);
    return report ? [{ ...report, start, chapterIndex, title: chapter.title }] : [];
  });
  if (!rows.some((r) => r.checked || r.skipped || r.replaced)) return null;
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
            {total > 0 && ' · '}
            {t('audiobook.retaken')} {replaced}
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
                  {row.flagged || row.skipped
                    ? t('dub.qc_result', { flagged: row.flagged, total: row.checked })
                    : t('dub.qc_clean', { total: row.checked })}
                </>
              )}
              {row.replaced > 0 && (
                <>
                  {' '}
                  · {t('audiobook.retaken')} {row.replaced}
                </>
              )}
              {row.skipped > 0 && (
                <>
                  {' '}
                  · {t('audiobook.skipped')} {row.skipped}
                </>
              )}
            </div>
            {(row.quality !== undefined || row.voiceChecked !== undefined) && (
              <div className="flex flex-wrap gap-x-3 text-muted-foreground tabular-nums">
                {row.quality !== undefined && (
                  <span>
                    {t('performanceProfile.quality')} · {row.quality}/100
                  </span>
                )}
                {row.voiceChecked !== undefined && (
                  <span>
                    {t('nav.voice')} · {row.voiceChecked}/{row.checked}
                  </span>
                )}
              </div>
            )}
            {row.examples.map((e, j) => (
              <div key={j} className="mt-1 border-l-2 border-primary/50 pl-2">
                <button
                  type="button"
                  className="inline-flex items-center gap-1 rounded px-1 py-0.5 font-mono text-primary hover:bg-muted"
                  onClick={() => {
                    setPreview('');
                    onPlay(row.start + e.start_s);
                  }}
                >
                  <PlayIcon className="size-3" aria-hidden="true" />
                  <span className="sr-only">{t('player.play')} </span>
                  {formatClock(row.start + e.start_s)}
                </button>
                {Array.isArray(e.issues) &&
                  (['voice', 'clipping', 'silence', 'invalid'] as const).map((issue) =>
                    e.issues.includes(issue) ? (
                      <span key={issue} className="ms-2">
                        {issue === 'voice' ? t('dub.voice_match') : t(`audioQuality.${issue}`)}
                      </span>
                    ) : null,
                  )}
                {Array.isArray(e.pitch_hz) &&
                  e.pitch_hz.length === 2 &&
                  e.pitch_hz.every((hz: unknown) => Number.isSafeInteger(hz)) && (
                    <span className="ms-2 tabular-nums">
                      {t('clone.cat_Pitch')} · {e.pitch_hz[0]} Hz → {e.pitch_hz[1]} Hz
                    </span>
                  )}
                {typeof e.expected === 'string' && (
                  <>
                    <div>
                      <span className="text-muted-foreground">{t('audiobook.script')} · </span>
                      {e.expected}
                    </div>
                    {e.expected !== e.heard && (
                      <div>
                        <span className="text-muted-foreground">{t('convert.transcript')} · </span>
                        {e.heard || '—'}
                      </div>
                    )}
                  </>
                )}
                {onApply &&
                  typeof e.take === 'string' &&
                  /^[0-9a-f]{64}$/.test(e.take) &&
                  Number.isSafeInteger(e.span) &&
                  e.span >= 0 &&
                  (e.revised === undefined || typeof e.revised === 'string') && (
                    <div className="mt-1 space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          aria-pressed={preview === e.take}
                          onClick={() => {
                            onPreview?.();
                            setPreview(preview === e.take ? '' : e.take);
                          }}
                        >
                          <PlayIcon />
                          {t('audiobook.retaken')}
                        </Button>
                        <label className="flex items-center gap-1">
                          <input
                            type="checkbox"
                            disabled={disabled || !complete}
                            checked={selection[row.chapterIndex]?.[e.span] === e.take}
                            onChange={(event) => {
                              const lines = { ...selection[row.chapterIndex] };
                              if (event.target.checked) lines[e.span] = e.take;
                              else delete lines[e.span];
                              const next = { ...selection };
                              if (Object.keys(lines).length) next[row.chapterIndex] = lines;
                              else delete next[row.chapterIndex];
                              setSelection(next);
                            }}
                          />
                          {t('gallery.use')}
                        </label>
                      </div>
                      {e.revised && <div className="text-muted-foreground">{e.revised}</div>}
                      {preview === e.take && (
                        <WaveformPlayer
                          autoPlay
                          showWaveform={false}
                          source="chapter-preview"
                          src={apiPath(
                            '/audio/' + encodeURIComponent('longform_cache/' + e.take + '.wav'),
                          )}
                        />
                      )}
                    </div>
                  )}
              </div>
            ))}
          </div>
        ))}
      </div>
      {count > 0 && onApply && complete && (
        <Button
          type="button"
          disabled={disabled}
          size="sm"
          className="mt-2 w-full"
          onClick={() => onApply(selection)}
        >
          {t('dub.paste_translation_apply', { count })}
        </Button>
      )}
    </details>
  );
}
