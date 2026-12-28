import { Spinner } from '@/components/ui/spinner';
import { LoadFailed } from '@/components/load-failed';
import { createGenerationSession } from './generation-session';
import { useComparison, setComparison } from './comparison-state';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { EngineNotice } from '@/components/engine-notice';
import { DisabledReason, firstReason } from '@/components/disabled-reason';
import { Input } from '@/components/ui/input';
import { PipelineFailure } from '@/components/pipeline-failure';
import { WaveformPlayer } from '@/components/waveform-player';
import { useProfiles } from '@/hooks/use-profiles';
import { generateClone } from '@/lib/api/generate';
import { cloneSettingsStore } from '@/lib/store/clone-settings';
import { acquireSynthesis } from '@/lib/synthesis-lock';
import { queryKeys } from '@/lib/query';
import { describeError } from '@/lib/api/client';
import { PRESETS } from '@shared/utils/constants';
import { beginAppActivity } from '@/lib/app-activity';
import { announceDroppedSpeech } from '@/lib/dropped-speech';
import { useTtsReadiness } from '@/hooks/use-tts-readiness';

export const compareSession = createGenerationSession({ stage: 0 });

export function CompareVoices() {
  const { t } = useTranslation();
  const profiles = useProfiles();
  const ttsBlocker = useTtsReadiness();
  const client = useQueryClient();
  const { text, voices, searches, urls } = useComparison();
  const setText = (value: string) => setComparison('text', value);
  const setVoices = (value: (current: string[]) => string[]) => setComparison('voices', value);
  const setSearches = (value: (current: string[]) => string[]) => setComparison('searches', value);
  const setUrls = (value: string[] | ((current: string[]) => string[])) =>
    setComparison('urls', value);
  const { stage, error, request } = compareSession.useSession();
  const busy = !!request;
  const patch = compareSession.patch;
  const availableProfiles = Array.isArray(profiles.data) ? profiles.data : [];
  const options = [
    ...availableProfiles.map((profile) => ({
      id: profile.id,
      name: profile.name,
      profileId: profile.id,
      instruct: profile.instruct || '',
      language: profile.language || 'Auto',
      seed: profile.seed ?? undefined,
    })),
    ...PRESETS.map((preset) => ({
      id: 'preset:' + preset.id,
      name: preset.name + ' ' + t('compare.preset_suffix'),
      profileId: undefined,
      instruct: Object.values(preset.attrs)
        .filter((value) => value !== 'Auto')
        .join(', '),
      language: 'Auto',
      seed: undefined,
    })),
  ];
  const selected = voices.map((id) => options.find((option) => option.id === id));
  const run = async () => {
    if (compareSession.request || !text.trim() || selected.some((voice) => !voice) || ttsBlocker)
      return;
    const release = acquireSynthesis();
    if (!release) {
      patch({ error: t('tts_errors.generation_in_progress') });
      return;
    }
    const controller = new AbortController();
    const finishActivity = beginAppActivity('synthesis');
    compareSession.start(controller);
    const settings = cloneSettingsStore.state;
    patch({ stage: 0 });
    setUrls(['', '']);
    try {
      for (let side = 0; side < 2; side++) {
        if (controller.signal.aborted) break;
        patch({ stage: side });
        const voice = selected[side]!;
        const result = await generateClone(
          {
            ...settings,
            text,
            profileId: voice.profileId,
            instruct: voice.instruct,
            language: voice.language,
            seed: voice.seed,
          },
          { signal: controller.signal },
        );
        if (controller.signal.aborted) break;
        announceDroppedSpeech(
          result.dropped,
          t(side === 0 ? 'compare.voice_a' : 'compare.voice_b') + ' · ' + voice.name,
        );
        const url = URL.createObjectURL(result.blob);
        setUrls((current) => current.map((old, index) => (index === side ? url : old)));
        void client.invalidateQueries({ queryKey: queryKeys.history });
      }
    } catch (error) {
      if (!controller.signal.aborted) patch({ error: describeError(error) });
    } finally {
      finishActivity();
      compareSession.finish(controller);
      release();
    }
  };

  return (
    <div className="mx-auto max-w-4xl studio-panel p-4 @min-[36rem]:p-6 space-y-5">
      <label className="block space-y-2 text-sm">
        <span className="block">{t('compare.test_phrase')}</span>
        <textarea
          dir="auto"
          value={text}
          disabled={busy}
          placeholder={t('compare.test_phrase_placeholder')}
          onChange={(event) => setText(event.target.value)}
          rows={4}
          className="w-full resize-y rounded-field border border-input bg-card p-3 text-sm leading-6 outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring"
        />
      </label>
      {profiles.isPending && <Spinner aria-label={t('common.loading')} />}
      {profiles.isError && !profiles.data && (
        <LoadFailed
          message={t('pronunciation.voices_error')}
          retry={() => void profiles.refetch()}
        />
      )}
      <div className="grid gap-4 @min-[37rem]:grid-cols-2">
        {[0, 1].map((side) => (
          <section
            key={side}
            className="min-w-0 space-y-3 rounded-xl border border-border/60 bg-background/50 p-3"
          >
            <h2 className="text-sm font-medium">
              {t(side === 0 ? 'compare.voice_a' : 'compare.voice_b')}
            </h2>
            <Input
              aria-label={
                t('compare.select_voice') +
                ' ' +
                t(side === 0 ? 'compare.voice_a' : 'compare.voice_b')
              }
              placeholder={t('preferences.search')}
              value={searches[side]}
              disabled={busy}
              onChange={(event) =>
                setSearches((current) =>
                  current.map((value, index) => (index === side ? event.target.value : value)),
                )
              }
            />
            <div className="max-h-44 space-y-1 overflow-y-auto rounded-lg border border-border/50 p-1">
              {options
                .filter((option) =>
                  option.name.toLowerCase().includes(searches[side].toLowerCase()),
                )
                .map((option) => (
                  <Button
                    key={option.id}
                    type="button"
                    variant={voices[side] === option.id ? 'secondary' : 'ghost'}
                    aria-pressed={voices[side] === option.id}
                    disabled={busy}
                    className="w-full justify-start truncate"
                    onClick={() => {
                      setVoices((current) =>
                        current.map((value, index) => (index === side ? option.id : value)),
                      );
                      setUrls((current) =>
                        current.map((value, index) => (index === side ? '' : value)),
                      );
                    }}
                  >
                    {option.name}
                  </Button>
                ))}
            </div>
            <p className="truncate text-sm text-muted-foreground">
              {selected[side]?.name || t('compare.select_voice')}
            </p>
            {urls[side] ? (
              <WaveformPlayer
                key={urls[side]}
                src={urls[side]}
                source={'compare-' + side}
                height={48}
              />
            ) : (
              <p className="text-xs text-muted-foreground">{t('compare.no_audio')}</p>
            )}
          </section>
        ))}
      </div>
      <DisabledReason
        reason={firstReason([
          [ttsBlocker === 'engine', t('engines.none_ready_title')],
          [!text.trim(), t('disabledReason.text_required')],
          [selected.some((voice) => !voice), t('disabledReason.voices_required')],
        ])}
      >
        {(describedBy) => (
          <Button
            type="button"
            disabled={
              busy || !text.trim() || selected.some((voice) => !voice) || ttsBlocker !== null
            }
            aria-describedby={describedBy}
            onClick={() => void run()}
          >
            {t(
              busy
                ? stage === 0
                  ? 'compare.generating_voice_a'
                  : 'compare.generating_voice_b'
                : 'compare.compare_btn',
            )}
          </Button>
        )}
      </DisabledReason>
      {busy && (
        <Button type="button" variant="ghost" onClick={() => request?.abort()}>
          {t('common.cancel')}
        </Button>
      )}
      {ttsBlocker === 'engine' && <EngineNotice operation="compare" compact />}
      {ttsBlocker === 'loading' && (
        <p role="status" className="text-sm text-muted-foreground">
          {t('preferences.loading')}
        </p>
      )}
      {error && <PipelineFailure fallback={error} onDismiss={() => patch({ error: '' })} />}
    </div>
  );
}
