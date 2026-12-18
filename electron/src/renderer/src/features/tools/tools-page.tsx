import { runRendererTask } from '@/lib/global-error-recovery';
import { AudioFileTool, audioSessions } from './audio-file-tool';
import { LoaderCircleIcon, ArrowLeftIcon, ArrowRightIcon } from 'lucide-react';
import { ConvertVoice, convertSession } from './convert-voice';
import { SoundEffects, effectsSession } from './sound-effects';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { CompareVoices, compareSession } from './compare-voices';
import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useSearch } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { cards, tools, type Tool, type ToolId } from './tool-catalogue';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { PipelineFailure } from '@/components/pipeline-failure';
import { DisabledReason, firstReason } from '@/components/disabled-reason';
import { MediaInput } from './media-input';
import { MediaSummary } from './media-summary';
import { ApiError, apiJson, describeError } from '@/lib/api/client';
import { LanguagePicker } from '@/features/clone/language-picker';
import { LANG_CODES } from '@shared/utils/languages';
const options = LANG_CODES.map((item) => item.label);
const tones: Record<ToolId, string> = {
  direction: '[--tone:var(--color-violet-500)] text-violet-700 dark:text-violet-300',
  'rate-fit': '[--tone:var(--color-sky-500)] text-sky-700 dark:text-sky-300',
  probe: '[--tone:var(--color-teal-500)] text-teal-700 dark:text-teal-300',
  compare: '[--tone:var(--color-amber-500)] text-amber-700 dark:text-amber-300',
  convert: '[--tone:var(--color-rose-500)] text-rose-700 dark:text-rose-300',
  cleanup: '[--tone:var(--color-emerald-500)] text-emerald-700 dark:text-emerald-300',
  converter: '[--tone:var(--color-orange-500)] text-orange-700 dark:text-orange-300',
  separate: '[--tone:var(--color-fuchsia-500)] text-fuchsia-700 dark:text-fuchsia-300',
  effects: '[--tone:var(--color-indigo-500)] text-indigo-700 dark:text-indigo-300',
};
// Decorative envelopes distinguish the tools, independent of playback state.
const envelopes: Record<ToolId, string> = {
  direction: '12358975322467321',
  'rate-fit': '23579753235797532',
  probe: '22222346964322222',
  compare: '12586431113598621',
  convert: '13587531357875731',
  cleanup: '58397563745222211',
  converter: '12345678987654321',
  separate: '12369721112796321',
  effects: '12749385729685321',
};

function ToolEnvelope({ id }: { id: ToolId }) {
  return (
    <svg
      aria-hidden="true"
      className="h-8 min-w-0 w-20 opacity-40 group-hover:opacity-80"
      viewBox="0 0 85 40"
    >
      {Array.from(envelopes[id], (n, i) => (
        <rect
          key={i}
          x={i * 5}
          y={20 - Number(n) * 2}
          width="3"
          height={Number(n) * 4}
          rx="1.5"
          fill="currentColor"
        />
      ))}
    </svg>
  );
}

export function ToolsPage() {
  const { t } = useTranslation();
  const { tool: active = null } = useSearch({ from: '/tools' });
  const navigate = useNavigate();
  const setActive = (tool: ToolId | null) =>
    runRendererTask('Switch audio tool', () =>
      navigate({ to: '/tools', search: tool ? { tool } : {} }),
    );

  const current = cards.find((card) => card.id === active);
  const selected = tools.find((tool) => tool.id === active);
  const busy: Partial<Record<ToolId, boolean>> = {
    cleanup: audioSessions.cleanup.useBusy(),
    converter: audioSessions.converter.useBusy(),
    separate: audioSessions.separate.useBusy(),
    effects: effectsSession.useBusy(),
    compare: compareSession.useBusy(),
    convert: convertSession.useBusy(),
  };
  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        {active && (
          <Button
            variant="ghost"
            size="icon-sm"
            title={t('tools.title')}
            onClick={() => setActive(null)}
          >
            <ArrowLeftIcon className="rtl:rotate-180" />
            <span className="sr-only">{t('tools.title')}</span>
          </Button>
        )}
        {current && (
          <span
            className={
              'grid size-7 shrink-0 place-items-center rounded-lg bg-(--tone)/10 ' +
              tones[current.id]
            }
          >
            <current.icon className="size-4" aria-hidden="true" />
          </span>
        )}
        <h1>{t(current?.label ?? 'tools.title')}</h1>
      </WorkspaceHeader>
      <section
        key={active ?? 'picker'}
        className="@container studio-scrollbar min-h-0 min-w-0 flex-1 overflow-y-auto px-4 py-5 lg:px-7 lg:py-7"
      >
        {active === null ? (
          <div className="mx-auto max-w-5xl space-y-6">
            <div>
              <p className="mt-1 text-sm text-muted-foreground">{t('tools.desc')}</p>
            </div>
            <div className="grid gap-3 @min-[30rem]:grid-cols-2 @min-[48rem]:grid-cols-3">
              {cards.map(({ id, label, description, icon: Icon }) => (
                <button
                  key={id}
                  type="button"
                  aria-label={t(label)}
                  aria-describedby={`tool-hint-${id}`}
                  onClick={() => setActive(id)}
                  className={
                    'group flex min-w-0 flex-col items-start gap-3 rounded-2xl border border-border/75 bg-card bg-linear-to-br from-(--tone)/10 to-transparent p-4 text-start transition-colors hover:border-(--tone)/50 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring motion-reduce:transition-none ' +
                    tones[id]
                  }
                >
                  <span className="flex w-full items-center gap-3">
                    <span className="me-auto grid size-10 shrink-0 place-items-center rounded-xl bg-(--tone)/15 ring-1 ring-current/15">
                      {busy[id] ? (
                        <LoaderCircleIcon className="motion-safe:animate-spin" />
                      ) : (
                        <Icon className="size-5" />
                      )}
                    </span>
                    <ToolEnvelope id={id} />
                    <ArrowRightIcon
                      aria-hidden="true"
                      className="size-4 text-muted-foreground rtl:rotate-180 motion-safe:transition-transform motion-safe:group-hover:translate-x-1 motion-safe:rtl:group-hover:-translate-x-1"
                    />
                  </span>
                  <span className="w-full space-y-1.5 break-words text-card-foreground">
                    <span className="block text-base font-semibold">{t(label)}</span>
                    <span
                      id={`tool-hint-${id}`}
                      className="block text-sm leading-5 text-muted-foreground"
                    >
                      {t(description)}
                    </span>
                  </span>
                </button>
              ))}
            </div>
          </div>
        ) : active === 'effects' ? (
          <SoundEffects />
        ) : active === 'convert' ? (
          <ConvertVoice />
        ) : active === 'compare' ? (
          <CompareVoices />
        ) : active === 'cleanup' || active === 'converter' || active === 'separate' ? (
          <AudioFileTool tool={active} />
        ) : selected ? (
          <ToolForm tool={selected} />
        ) : null}
      </section>
    </div>
  );
}
function ToolForm({ tool }: { tool: Tool }) {
  const { t } = useTranslation();
  const [text, setText] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [slot, setSlot] = useState('2');
  const [language, setLanguage] = useState('English');
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const valid =
    (tool.id === 'probe' ? Boolean(file) : Boolean(text.trim())) &&
    (tool.id !== 'rate-fit' || (Number.isFinite(Number(slot)) && Number(slot) > 0));
  const run = async () => {
    if (request.current || !valid) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const init = { method: 'POST', signal: controller.signal };
      let data: Record<string, unknown>;
      if (tool.id === 'probe' && file) {
        const body = new FormData();
        body.append('media', file);
        data = await apiJson('/tools/inspect', { ...init, body });
      } else {
        const payload =
          tool.id === 'direction'
            ? { text }
            : {
                text,
                slot_seconds: Number(slot),
                target_lang: LANG_CODES.find((item) => item.label === language)?.code,
              };
        data = await apiJson('/tools/' + tool.id, {
          ...init,
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
      }
      if (!controller.signal.aborted) setResult(data);
    } catch (error) {
      if (!controller.signal.aborted) {
        setError(
          tool.id === 'probe' && error instanceof ApiError && error.status === 422
            ? t('dub.input_issue_unsupported')
            : describeError(error),
        );
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
      request.current = null;
    }
  };
  return (
    <form
      className="mx-auto max-w-3xl studio-panel p-4 @min-[36rem]:p-6 space-y-5"
      onSubmit={(event) => {
        event.preventDefault();
        void run();
      }}
    >
      <p className="text-sm leading-6 text-muted-foreground">{t('tools.' + tool.description)}</p>
      {tool.id === 'probe' ? (
        <MediaInput
          label={t('transcriptions.upload_media')}
          file={file}
          video
          disabled={busy}
          onFile={(next) => {
            setFile(next);
            setResult(null);
            setError(null);
          }}
        />
      ) : (
        <label className="block space-y-2 text-sm">
          <span>{t(tool.id === 'direction' ? 'tools.direction' : 'tools.translated_line')}</span>
          <textarea
            dir="auto"
            className="min-h-36 w-full resize-y rounded-field border border-input bg-card p-3 leading-7 outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring"
            disabled={busy}
            placeholder={t(
              tool.id === 'direction'
                ? 'tools.placeholder_direction'
                : 'tools.placeholder_rate_fit',
            )}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              setResult(null);
            }}
          />
        </label>
      )}
      {tool.id === 'rate-fit' && (
        // One row of equal-height fields with their labels on the same baseline.
        <div className="grid grid-cols-[minmax(0,10rem)_minmax(0,16rem)] items-start gap-4 max-sm:grid-cols-1">
          <label className="block space-y-2 text-sm">
            <span className="block">{t('tools.slot_seconds')}</span>
            <Input
              type="number"
              min="0.1"
              step="0.1"
              value={slot}
              disabled={busy}
              onChange={(event) => {
                setSlot(event.target.value);
                setResult(null);
              }}
            />
          </label>
          <div role="group" aria-label={t('tools.target_language')} className="space-y-2 text-sm">
            <p aria-hidden="true">{t('tools.target_language')}</p>
            <LanguagePicker
              value={language}
              options={options}
              disabled={busy}
              onValueChange={(value) => {
                setLanguage(value);
                setResult(null);
              }}
            />
          </div>
        </div>
      )}
      <DisabledReason
        reason={firstReason([
          [tool.id === 'probe' && !file, t('transcriptions.upload_media')],
          [tool.id !== 'probe' && !text.trim(), t('disabledReason.text_required')],
          [!valid, t('disabledReason.slot_required')],
        ])}
      >
        {(describedBy) => (
          <Button type="submit" disabled={busy || !valid} aria-describedby={describedBy}>
            {t(busy ? 'common.loading' : 'tools.' + tool.action)}
          </Button>
        )}
      </DisabledReason>
      {error && <PipelineFailure fallback={error} onDismiss={() => setError(null)} />}
      {tool.id === 'probe' && (
        <Link to="/settings/media" className="block text-sm text-primary hover:underline">
          {t('settings.audio_tools')}
        </Link>
      )}
      {result && (
        <div role="region" aria-label={t('tools.result')} className="studio-panel space-y-4 p-4">
          {Boolean(result.error) && <PipelineFailure fallback={describeError(result.error)} />}
          {tool.id === 'probe' ? (
            <MediaSummary data={result} />
          ) : (
            <>
              <dl className="space-y-3 text-sm">
                {(tool.id === 'direction'
                  ? [
                      ['method', 'method'],
                      ['instruct_prompt', 'tts_instruct'],
                      ['translate_hint', 'translate_hint'],
                      ['rate_bias', 'rate_bias'],
                    ]
                  : [
                      ['method', 'method'],
                      ['ratio', 'ratio'],
                      ['attempts', 'attempts'],
                      ['text', 'result'],
                    ]
                ).map(([key, label]) => (
                  <div key={key}>
                    <dt className="text-xs text-muted-foreground">{t('tools.' + label)}</dt>
                    <dd className="mt-1 whitespace-pre-wrap">
                      {result[key] == null ? '?' : String(result[key])}
                    </dd>
                  </div>
                ))}
              </dl>
              {tool.id === 'direction' &&
                ['tokens', 'taxonomy'].map((key) => (
                  <details key={key} className="text-xs">
                    <summary className="cursor-pointer">{t('tools.' + key)}</summary>
                    <pre className="mt-2 overflow-x-auto whitespace-pre-wrap break-words">
                      {JSON.stringify(result[key], null, 2)}
                    </pre>
                  </details>
                ))}
            </>
          )}
        </div>
      )}
    </form>
  );
}
