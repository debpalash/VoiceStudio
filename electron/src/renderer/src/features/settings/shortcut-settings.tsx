import { DictationDemo } from '@/components/dictation-demo';
import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { KeyboardIcon, ArrowRightIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { ApiError, apiJson } from '@/lib/api/client';
import {
  dictationPreferencesKey,
  nativeShortcutKey,
  useDictationPreferences,
} from '@/hooks/use-native-dictation';
import { keyEventToAccelerator, isPureModifierEvent } from '@shared/utils/shortcutAccelerator';
import { SettingsSection, SettingsRow } from './settings-layout';

export function ShortcutSettings() {
  const { t } = useTranslation();
  const api = window.voicestudio?.capture;
  const client = useQueryClient();
  const prefs = useDictationPreferences();
  const shortcut = useQuery({
    queryKey: nativeShortcutKey,
    enabled: !!api,
    queryFn: () => api!.getShortcut(),
  });
  const [recording, setRecording] = useState(false);
  const recordButton = useRef<HTMLButtonElement>(null);
  const [pending, setPending] = useState('');
  const [rejected, setRejected] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [verifiedShortcut, setVerifiedShortcut] = useState<string | null>(null);
  // `hintDraft` is null whenever the field simply mirrors the stored hint, so a
  // refreshed stored value shows through; it holds text only for a real, unsaved edit.
  const [hintDraft, setHintDraft] = useState<string | null>(null);
  const [hintSaveFailed, setHintSaveFailed] = useState(false);
  const storedHint = prefs.data?.prompt ?? '';
  const hint = hintDraft ?? storedHint;
  const [vocabDraft, setVocabDraft] = useState<string | null>(null);
  const [vocabError, setVocabError] = useState<false | 'invalid' | 'failed'>(false);
  const storedVocab = prefs.data?.asr_vocabulary ?? '';
  const vocab = vocabDraft ?? storedVocab;
  useEffect(() => api?.onShortcutPressed?.(setVerifiedShortcut), [api]);
  useEffect(() => {
    if (!recording) return;
    const cancel = () => {
      setRecording(false);
      setPending('');
      setRejected(false);
    };
    const key = (event: KeyboardEvent) => {
      const button = recordButton.current;
      // The disclosure closes before the browser dispatches its toggle event.
      if (!button || button.closest('details')?.open === false) {
        cancel();
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      if (event.key === 'Escape') {
        cancel();
        return;
      }
      const value = keyEventToAccelerator(event);
      if (!value) {
        if (!isPureModifierEvent(event)) setRejected(true);
        return;
      }
      setPending(value);
      setRejected(false);
      setRecording(false);
    };
    window.addEventListener('keydown', key, true);
    window.addEventListener('blur', cancel);
    return () => {
      window.removeEventListener('keydown', key, true);
      window.removeEventListener('blur', cancel);
    };
  }, [recording]);
  const save = async (value: string) => {
    if (!api) return;
    setBusy(true);
    setError(false);
    try {
      const saved = await api.setShortcut(value);
      client.setQueryData(nativeShortcutKey, saved);
      setPending('');
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };
  const mode = async (value: 'hold' | 'toggle') => {
    if (!prefs.data) return;
    setBusy(true);
    setError(false);
    try {
      await apiJson('/dictation/prefs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: value }),
      });
      await api?.syncPreferences({ enabled: prefs.data.enabled, mode: value });
      await client.invalidateQueries({ queryKey: dictationPreferencesKey });
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };
  const storeHint = async () => {
    setBusy(true);
    setHintSaveFailed(false);
    const request = apiJson('/dictation/prefs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt: hint }),
    });
    try {
      await request;
      await client.invalidateQueries({ queryKey: dictationPreferencesKey });
      setHintDraft(null);
    } catch {
      setHintSaveFailed(true);
    }
    setBusy(false);
  };
  const storeVocabulary = async () => {
    setBusy(true);
    setVocabError(false);
    try {
      await apiJson('/dictation/prefs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ asr_vocabulary: vocab }),
      });
      // Show the saved list even if the follow-up refetch fails.
      client.setQueryData(dictationPreferencesKey, (old: object | undefined) =>
        old ? { ...old, asr_vocabulary: vocab.trim() } : old,
      );
      setVocabDraft(null);
      void client.invalidateQueries({ queryKey: dictationPreferencesKey });
    } catch (error) {
      setVocabError(error instanceof ApiError && error.status === 400 ? 'invalid' : 'failed');
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <DictationDemo />
      <SettingsSection
        collapsible
        icon={KeyboardIcon}
        title={t('settings.shortcut')}
        onCollapse={() => setRecording(false)}
      >
        <SettingsRow
          id="dictation-mode"
          title={t('voicePanel.mode_label')}
          descriptionOnDemand
          description={t('voicePanel.mode_sub')}
        >
          {(['toggle', 'hold'] as const).map((value) => (
            <Button
              key={value}
              size="sm"
              variant={prefs.data?.mode === value ? 'secondary' : 'ghost'}
              aria-pressed={prefs.data?.mode === value}
              disabled={busy || !prefs.data}
              onClick={() => void mode(value)}
            >
              {t('voicePanel.mode_' + value)}
            </Button>
          ))}
        </SettingsRow>
        <SettingsRow
          id="dictation-prompt"
          title={t('voicePanel.prompt_label')}
          descriptionOnDemand
          description={t('voicePanel.prompt_sub')}
        >
          <Textarea
            aria-labelledby="dictation-prompt"
            maxLength={1000}
            className="min-h-20 w-full @2xl:w-96"
            value={hint}
            disabled={busy || !prefs.data}
            onChange={(event) =>
              setHintDraft(event.target.value === storedHint ? null : event.target.value)
            }
          />
          <Button
            size="sm"
            disabled={busy || !prefs.data || hint.trim() === storedHint}
            onClick={() => void storeHint()}
          >
            {t('common.save')}
          </Button>
          {hintSaveFailed && (
            <span role="alert" className="text-xs text-destructive">
              {t('common.error')}
            </span>
          )}
        </SettingsRow>
        {typeof prefs.data?.asr_vocabulary === 'string' && (
          <SettingsRow
            id="asr-vocabulary"
            title={t('voicePanel.vocabulary_label')}
            descriptionOnDemand
            description={t('voicePanel.vocabulary_sub')}
          >
            <Textarea
              aria-labelledby="asr-vocabulary"
              maxLength={4096}
              className="min-h-20 w-full @2xl:w-96"
              value={vocab}
              disabled={busy || !prefs.data}
              onChange={(event) =>
                setVocabDraft(event.target.value === storedVocab ? null : event.target.value)
              }
            />
            {vocab.trim() !== storedVocab && (
              <Button
                size="sm"
                disabled={busy || !prefs.data}
                onClick={() => void storeVocabulary()}
              >
                {t('common.save')}
              </Button>
            )}
            {vocabError && (
              <span role="alert" className="text-xs text-destructive">
                {t(vocabError === 'invalid' ? 'voicePanel.vocabulary_invalid' : 'common.error')}
              </span>
            )}
          </SettingsRow>
        )}
        {api && (
          <>
            {/* The shortcut, its check and the buttons that change it share one row. */}
            <SettingsRow
              id="dictation-shortcut"
              title={t('capture.active_shortcut')}
              description={t(
                !shortcut.data?.active
                  ? 'demo.dictation_status_warn'
                  : verifiedShortcut === shortcut.data.accelerator
                    ? 'demo.dictation_status_ok'
                    : 'demo.dictation_status_pending',
              )}
            >
              <div className="flex flex-wrap items-center gap-2">
                {/* The registered key stays shown: the status describes it, not a draft. */}
                <kbd className="text-xs">{shortcut.data?.accelerator || t('common.loading')}</kbd>
                {pending && (
                  <>
                    <ArrowRightIcon aria-hidden="true" className="size-3.5 text-muted-foreground" />
                    <kbd data-slot="shortcut-draft" className="text-xs">
                      {pending}
                    </kbd>
                    <Button size="sm" disabled={busy} onClick={() => void save(pending)}>
                      {t('common.save')}
                    </Button>
                  </>
                )}
                <Button
                  ref={recordButton}
                  variant="outline"
                  size="sm"
                  disabled={busy}
                  onClick={() => {
                    setRecording(!recording);
                    setPending('');
                    setRejected(false);
                  }}
                >
                  <KeyboardIcon />
                  {t(recording ? 'common.cancel' : 'capture.record_shortcut')}
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={busy || recording}
                  onClick={() => void save('CmdOrCtrl+Shift+Space')}
                >
                  {t('settings.shortcut_reset')}
                </Button>
                {recording && (
                  <span role="status" className="text-xs text-muted-foreground">
                    {t(rejected ? 'capture.needs_modifier' : 'capture.press_key')}
                  </span>
                )}
              </div>
            </SettingsRow>
            {(shortcut.data?.error || shortcut.isError || error) && (
              <div
                role="alert"
                className="flex items-center justify-between gap-3 px-4 py-3 text-sm text-destructive"
              >
                <span>{t('common.error')}</span>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => void save(shortcut.data?.accelerator || 'CmdOrCtrl+Shift+Space')}
                >
                  {t('common.retry')}
                </Button>
              </div>
            )}
          </>
        )}
        {!api && error && (
          <p role="alert" className="p-4 text-sm text-destructive">
            {t('common.error')}
          </p>
        )}
      </SettingsSection>
    </>
  );
}
