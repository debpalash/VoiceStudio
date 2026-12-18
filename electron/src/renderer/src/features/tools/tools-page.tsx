import '@/features/home/home-page.css';
import {
  LoaderCircleIcon,
  AudioLinesIcon,
  AudioWaveformIcon,
  GitCompareArrowsIcon,
  ArrowLeftIcon,
  ArrowRightIcon,
} from 'lucide-react';
import { ConvertVoice, convertSession } from './convert-voice';
import { SoundEffects, effectsSession } from './sound-effects';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { CompareVoices, compareSession } from './compare-voices';
import { useEffect, useRef, useState } from 'react';
import { Link } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { SparklesIcon, TargetIcon, ActivityIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { PipelineFailure } from '@/components/pipeline-failure';
import { DisabledReason, firstReason } from '@/components/disabled-reason';
import { apiJson, describeError } from '@/lib/api/client';
import { LanguagePicker } from '@/features/clone/language-picker';
import { LANG_CODES } from '@shared/utils/languages';
const options = LANG_CODES.map((item) => item.label);
const tools = [
  {
    id: 'direction',
    label: 'directorial_ai',
    description: 'directorial_desc',
    action: 'parse',
    icon: SparklesIcon,
  },
  {
    id: 'rate-fit',
    label: 'speech_rate_fit',
    description: 'speech_rate_desc',
    action: 'fit',
    icon: TargetIcon,
  },
  {
    id: 'probe',
    label: 'probe_file',
    description: 'probe_desc',
    action: 'probe',
    icon: ActivityIcon,
  },
] as const;
type Tool = (typeof tools)[number];
type ToolId = Tool['id'] | 'effects' | 'convert' | 'compare';
const cards = [
  ...tools.map((tool) => ({
    ...tool,
    label: 'tools.' + tool.label,
    description: 'tools.' + tool.description,
  })),
  {
    id: 'compare',
    label: 'compare.title',
    description: 'compare.test_phrase_placeholder',
    icon: GitCompareArrowsIcon,
  },
  {
    id: 'convert',
    label: 'convert.convert',
    description: 'convert.need_source_and_voice',
    icon: AudioWaveformIcon,
  },
  { id: 'effects', label: 'sfx.title', description: 'sfx.prompt_label', icon: AudioLinesIcon },
] as const;
const tones: Record<ToolId, string> = {
  direction: 'bg-violet-500/15 text-violet-700 dark:text-violet-300',
  'rate-fit': 'bg-sky-500/15 text-sky-700 dark:text-sky-300',
  probe: 'bg-teal-500/15 text-teal-700 dark:text-teal-300',
  compare: 'bg-amber-500/15 text-amber-800 dark:text-amber-200',
  convert: 'bg-rose-500/15 text-rose-700 dark:text-rose-300',
  effects: 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300',
};
export function ToolsPage() {
  const { t } = useTranslation();
  const [active, setActive] = useState<ToolId | null>(null);
  const selected = tools.find((tool) => tool.id === active);
  const busy: Partial<Record<ToolId, boolean>> = {
    effects: effectsSession.useBusy(),
    compare: compareSession.useBusy(),
    convert: convertSession.useBusy(),
  };
  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        {active && (
          <Button variant="ghost" size="sm" onClick={() => setActive(null)}>
            <ArrowLeftIcon />
            {t('tools.title')}
          </Button>
        )}
        <h1>{t(cards.find((card) => card.id === active)?.label ?? 'tools.title')}</h1>
      </WorkspaceHeader>
      <section
        key={active ?? 'picker'}
        className="@container min-w-0 flex-1 overflow-y-auto px-6 py-8"
      >
        {active === null ? (
          <div className="mx-auto max-w-5xl space-y-6">
            <div>
              <h2 className="text-2xl font-semibold tracking-tight">{t('tools.title')}</h2>
              <p className="mt-1 text-sm text-muted-foreground">{t('tools.desc')}</p>
            </div>
            <div className="grid gap-3 @min-[40rem]:grid-cols-2 @min-[59rem]:grid-cols-3">
              {cards.map(({ id, label, description, icon: Icon }) => (
                <button
                  key={id}
                  type="button"
                  aria-label={t(label)}
                  onClick={() => setActive(id)}
                  className="home-destination group flex-col items-start! gap-4! rounded-2xl! border bg-card p-5! text-start hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <span className="flex w-full items-center justify-between">
                    <span
                      className={
                        'grid size-11 place-items-center rounded-xl ring-1 ring-current/15 ' +
                        tones[id]
                      }
                    >
                      {busy[id] ? (
                        <LoaderCircleIcon className="motion-safe:animate-spin" />
                      ) : (
                        <Icon className="size-5" />
                      )}
                    </span>
                    <ArrowRightIcon
                      aria-hidden="true"
                      className="size-4 text-muted-foreground transition-transform group-hover:translate-x-1"
                    />
                  </span>
                  <span className="space-y-1.5">
                    <span className="block font-semibold">{t(label)}</span>
                    <span className="block text-sm leading-5 text-muted-foreground">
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
  const [slot, setSlot] = useState('2');
  const [language, setLanguage] = useState('English');
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const valid =
    Boolean(text.trim()) &&
    (tool.id !== 'rate-fit' || (Number.isFinite(Number(slot)) && Number(slot) > 0));
  const run = async () => {
    if (request.current || !valid) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const body =
        tool.id === 'probe'
          ? { path: text.trim() }
          : tool.id === 'direction'
            ? { text }
            : {
                text,
                slot_seconds: Number(slot),
                target_lang: LANG_CODES.find((item) => item.label === language)?.code,
              };
      const data = await apiJson<Record<string, unknown>>('/tools/' + tool.id, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: controller.signal,
      });
      if (!controller.signal.aborted) setResult(data);
    } catch (error) {
      if (!controller.signal.aborted) setError(describeError(error));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
      request.current = null;
    }
  };
  return (
    <form
      className="mx-auto max-w-3xl space-y-5"
      onSubmit={(event) => {
        event.preventDefault();
        void run();
      }}
    >
      <div>
        <h2 className="text-lg font-medium">{t('tools.' + tool.label)}</h2>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          {t('tools.' + tool.description)}
        </p>
      </div>
      <label className="block space-y-2 text-sm">
        <span>
          {t(
            tool.id === 'probe'
              ? 'tools.absolute_path'
              : tool.id === 'direction'
                ? 'tools.direction'
                : 'tools.translated_line',
          )}
        </span>
        {tool.id === 'probe' ? (
          <Input
            disabled={busy}
            placeholder={t('tools.probe_placeholder')}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              setResult(null);
            }}
          />
        ) : (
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
        )}
      </label>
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
          [
            !text.trim(),
            t(
              tool.id === 'probe' ? 'disabledReason.path_required' : 'disabledReason.text_required',
            ),
          ],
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
            <pre className="overflow-x-auto whitespace-pre-wrap break-words text-xs">
              {JSON.stringify(result, null, 2)}
            </pre>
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
