import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useStore } from '@tanstack/react-store';
import { AudioLinesIcon, CheckIcon, InfoIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { PipelineFailure } from '@/components/pipeline-failure';
import { SynthesisDock } from '@/components/synthesis-dock';
import { OutputPanel } from '@/features/clone/output-panel';
import { isSynthesizeShortcut } from '@/features/clone/synthesize-shortcut';
import { DesignComposer } from '@/features/design/design-composer';
import { useEngines } from '@/hooks/use-engines';
import { useProfiles } from '@/hooks/use-profiles';
import { useGenerateClone } from '@/hooks/use-generate';
import { apiJson, describeError } from '@/lib/api/client';
import type { Profile } from '@/lib/api/types';
import { queryKeys } from '@/lib/query';
import { GalleryVoiceList } from './gallery-voice-list';
import { RecentTakes } from './recent-takes';
import { speechDraft } from './speech-draft';
import { VoiceAvatar, VoiceDetails } from './voice-identity';

/** Text to speech: pick a Voice Gallery voice, write a script, generate. */
export function SpeechPage() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const { text, voice } = useStore(speechDraft);
  const generation = useGenerateClone();
  const engineName = useEngines().activeTts?.display_name ?? '';
  const [preparing, setPreparing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const operation = useRef<AbortController | null>(null);
  const scriptRef = useRef<HTMLTextAreaElement>(null);
  useEffect(() => () => operation.current?.abort(), []);

  const busy = preparing || generation.isGenerating;
  const profiles = useProfiles().data;
  const saved = voice && profiles?.find((item) => item.personality === 'archetype:' + voice.id);
  const blocker = saved ? generation.designBlockerFor(saved) : generation.designBlocker;
  const ready = Boolean(voice && text.trim()) && !preparing;

  const synthesize = async () => {
    if (!voice || !ready || busy || blocker || operation.current) return;
    const active = new AbortController();
    operation.current = active;
    setPreparing(true);
    setError(null);
    try {
      // Same step as "Use voice" in the Gallery: it reuses the voice when already saved.
      const { profile_id } = await apiJson<{ profile_id: string }>(
        '/archetypes/' + encodeURIComponent(voice.id) + '/use',
        { method: 'POST', signal: active.signal },
      );
      const updated = await apiJson<Profile[]>('/profiles', { signal: active.signal });
      if (active.signal.aborted) return;
      client.setQueryData(queryKeys.profiles, updated);
      const profile = updated.find((item) => item.id === profile_id);
      if (!profile) throw new Error('Saved profile missing');
      const issue = generation.designBlockerFor(profile);
      if (issue === 'cloning') {
        setError(t('designWorkspace.engine_cannot_reuse_sample', { engine: engineName }));
        return;
      }
      if (issue) return;
      // No instruct or seed: the backend then speaks with the voice's own recipe.
      void generation.generateDesign({ text, instruct: '', profileId: profile.id });
    } catch (cause) {
      if (!active.signal.aborted)
        setError(t('gallery.use_failed', { message: describeError(cause) }));
    } finally {
      operation.current = null;
      if (!active.signal.aborted) setPreparing(false);
    }
  };

  // What Synthesize is still waiting for, in the order the page asks for it.
  const missing = !voice
    ? t('cloneFlow.choose_voice')
    : !text.trim()
      ? t('tts_errors.enter_text')
      : null;

  const reuseScript = (next: string) => {
    const before = speechDraft.state.text;
    if (next !== before) {
      speechDraft.setState((draft) => ({ ...draft, text: next }));
      if (before.trim())
        toast(t('scriptEdit.replaced'), {
          // The default corner covers Synthesize.
          position: 'top-right',
          action: {
            label: t('scriptEdit.undo'),
            onClick: () => speechDraft.setState((draft) => ({ ...draft, text: before })),
          },
        });
    }
    scriptRef.current?.focus();
  };

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.defaultPrevented || !isSynthesizeShortcut(event.nativeEvent)) return;
    event.preventDefault();
    void synthesize();
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        <h1 className="text-sm font-medium">{t('sidebarTools.tts')}</h1>
      </WorkspaceHeader>
      <div className="flex min-h-0 flex-1 @max-[48rem]:flex-col">
        <GalleryVoiceList
          selectedId={voice?.id ?? null}
          disabled={preparing}
          onSelect={(next) => {
            speechDraft.setState((draft) => ({ ...draft, voice: next }));
            setError(null);
            scriptRef.current?.focus();
          }}
        />
        <section className="flex min-h-0 min-w-0 flex-1 flex-col" onKeyDown={onKeyDown}>
          <div className="studio-scrollbar mx-auto flex min-h-0 w-full max-w-4xl flex-1 flex-col gap-3 overflow-y-auto px-3 py-4 @lg:px-6 @max-[48rem]:gap-2 @max-[48rem]:py-2">
            {error && <PipelineFailure fallback={error} onDismiss={() => setError(null)} />}
            <div className="flex min-h-12 shrink-0 items-center gap-3 px-1 @max-[48rem]:min-h-9">
              {voice ? (
                <>
                  <VoiceAvatar
                    id={voice.id}
                    gender={voice.facets.gender}
                    className="size-12 @max-[48rem]:size-9"
                  />
                  <div className="min-w-0">
                    <p className="truncate font-semibold">{voice.name}</p>
                    <VoiceDetails voice={voice} />
                  </div>
                </>
              ) : (
                <>
                  <span className="grid size-10 shrink-0 place-items-center rounded-full border border-dashed border-border text-muted-foreground">
                    <AudioLinesIcon aria-hidden="true" className="size-4" />
                  </span>
                  <p className="text-sm text-muted-foreground">{t('cloneFlow.choose_voice')}</p>
                </>
              )}
            </div>
            <div className="flex min-h-36 flex-1 flex-col rounded-2xl border border-border/60 bg-card/45 p-3 focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/15 @min-[48rem]:p-4">
              <label
                htmlFor="speech-script"
                className="px-1 text-sm font-medium text-muted-foreground"
              >
                {t('clone.text_label')}
              </label>
              <textarea
                ref={scriptRef}
                id="speech-script"
                dir="auto"
                className="mt-1 min-h-0 flex-1 resize-none rounded-lg bg-transparent px-1 py-2 text-lg leading-8 outline-none placeholder:text-muted-foreground"
                value={text}
                placeholder={
                  voice
                    ? t('cloneFlow.prompt_named', { name: voice.name })
                    : t('clone.prompt_placeholder')
                }
                onChange={(event) => {
                  const next = event.target.value;
                  speechDraft.setState((draft) => ({ ...draft, text: next }));
                }}
              />
              <span className="border-t border-border/50 pt-2 text-end text-xs text-muted-foreground tabular-nums">
                {t('clone.characters', { count: text.length })}
              </span>
            </div>
            <RecentTakes onReuse={reuseScript} />
          </div>
          <SynthesisDock output={<OutputPanel />}>
            {/* Always one line, so the script box never jumps while typing. */}
            {!blocker && !generation.isGenerating && (
              <p
                role="status"
                className="flex min-w-0 items-center gap-2 px-4 pt-3 text-xs text-muted-foreground"
              >
                {missing ? (
                  <InfoIcon aria-hidden="true" className="size-3.5 shrink-0" />
                ) : (
                  <CheckIcon aria-hidden="true" className="size-3.5 shrink-0 text-primary" />
                )}
                <span className="truncate">{missing ?? voice?.name}</span>
              </p>
            )}
            <DesignComposer
              generation={generation}
              blocker={blocker}
              ready={ready}
              engineName={engineName}
              text={text}
              onSynthesize={() => void synthesize()}
            />
          </SynthesisDock>
        </section>
      </div>
    </div>
  );
}
