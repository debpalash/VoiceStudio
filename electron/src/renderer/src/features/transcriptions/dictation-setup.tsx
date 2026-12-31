import { LoadFailed } from '@/components/load-failed';
import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { CheckIcon, DownloadIcon, CircleCheckIcon, LanguagesIcon } from 'lucide-react';
// @ts-expect-error Shared JSX component has no TypeScript declarations.
import SearchableSelect from '@shared/components/SearchableSelect.jsx';
import { Button, buttonVariants } from '@/components/ui/button';
import { AgentFixButton } from '@/components/agent-fix-button';
import { SpeechToTextOff, useSpeechToTextOff } from '@/components/speech-to-text-off';
import { InstallProgress } from '@/components/model-install-progress';
import { useModelInstall } from '@/hooks/use-model-install';
import { apiJson, describeError } from '@/lib/api/client';
import { languageDisplayName } from '@/lib/language-options';
import { askBeforeDownload } from '@/features/settings/model-license-contract';
import { fmtBytes } from '@shared/components/settings/models/format';

interface DictationModel {
  id: string;
  repo_id: string;
  label: string;
  tag: 'offline' | 'streaming';
  recommended: boolean;
  size_gb: number;
  languages?: string;
  installed: boolean;
}

interface DictationCatalogue {
  models: DictationModel[];
  engine_available: boolean;
  can_import?: boolean;
}

interface DictationSetupProps {
  onReady: () => void;
  compact?: boolean;
  currentId?: string;
  onPending?: (pending: boolean) => void;
  ready?: boolean;
  disabled?: boolean;
}

export function DictationSetup(props: DictationSetupProps) {
  // Choosing a model cannot help while speech to text is turned off.
  if (useSpeechToTextOff()) return <SpeechToTextOff onEnabled={props.onReady} />;
  return <DictationModelSetup {...props} />;
}

function DictationModelSetup({
  onReady,
  compact,
  currentId,
  onPending,
  ready,
  disabled,
}: DictationSetupProps) {
  const { t, i18n } = useTranslation();
  const locale = i18n?.language || 'en';
  const [picked, setPicked] = useState('');
  const [activating, setActivating] = useState(false);
  const [importing, setImporting] = useState(false);
  const client = useQueryClient();
  const [failed, setFailed] = useState<string | null>(null);
  const catalogue = useQuery({
    queryKey: ['dictation-setup-models'],
    queryFn: () => apiJson<DictationCatalogue>('/dictation/models'),
  });
  const refresh = () =>
    Promise.all(
      [
        'dictation-setup-models',
        'transcription-readiness',
        'settings-dictation',
        'sidebar-dictation',
        'model-catalogue',
      ].map((key) => client.invalidateQueries({ queryKey: [key] })),
    )
      .then(onReady)
      .catch((error) => setFailed(describeError(error)));
  const install = useModelInstall(undefined, {
    onReady: () => void refresh(),
  });
  const models = Array.isArray(catalogue.data?.models) ? catalogue.data.models : [];
  const activeModel =
    models.find(
      (model) => model.repo_id === install.repoId && model.id === (picked || currentId),
    ) ?? models.find((model) => model.repo_id === install.repoId);
  const installing = install.active;

  const selection = models.find((m) => m.id === picked);
  const primary =
    selection ??
    models.find((m) => m.id === currentId) ??
    models.find((m) => m.installed) ??
    models.find((m) => m.recommended) ??
    models[0];
  const pending =
    activating || importing || installing || Boolean(selection && selection.id !== currentId);
  useEffect(() => {
    onPending?.(pending);
    return () => onPending?.(false);
  }, [pending, onPending]);
  const options = useMemo(
    () =>
      models.map((model) => {
        const lang = model.languages ?? '';
        const language = /^\d+$/.test(lang)
          ? t('exportModal.languages') + ' · ' + lang
          : languageDisplayName(lang, locale);
        const tiny = model.id.startsWith('tinyasr-');
        const feature =
          tiny || ['asr-qwen-06', 'asr-whisper-turbo'].includes(model.id)
            ? t('voicePanel.vocabulary_label')
            : ['asr-parakeet-v3', 'asr-cohere-2'].includes(model.id)
              ? t('bootstrap.auto_detect')
              : model.id === 'asr-nemotron-35'
                ? t('transcriptions.capture')
                : '';
        return {
          value: model.id,
          // Keep the full code searchable and visible for script variants (ja-Kana, ja-Hira).
          label: [model.label, language, tiny && locale !== 'en' && languageDisplayName(lang, 'en')]
            .filter(Boolean)
            .join(' '),
          title: tiny && language ? language : model.label,
          variant: tiny && language ? model.label : '',
          detail: [tiny ? model.label : language, feature].filter(Boolean).join(' · '),
          installed: model.installed,
          status: model.installed
            ? t('asr_missing.installed')
            : fmtBytes(model.size_gb * 1024 ** 3),
        };
      }),
    [models, locale, t],
  );

  type Option = (typeof options)[number];
  const renderModel = (option: Option, collapsed = false) => (
    <span className="flex min-w-0 items-center gap-3 text-start">
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span
          className="truncate text-sm font-medium"
          title={collapsed && option.variant ? option.title + ' · ' + option.variant : option.title}
        >
          {option.title}
          {collapsed && option.variant && (
            <span className="ms-2 text-xs font-normal text-muted-foreground">{option.variant}</span>
          )}
        </span>
        {!collapsed && option.detail && (
          <span className="whitespace-normal text-xs font-normal text-muted-foreground [overflow-wrap:anywhere]">
            {option.detail}
          </span>
        )}
      </span>
      {!collapsed && option.status && (
        <span className="inline-flex max-w-[40%] items-center gap-1.5 whitespace-normal text-xs font-normal text-muted-foreground tabular-nums [overflow-wrap:anywhere]">
          {option.installed ? (
            <CircleCheckIcon aria-hidden="true" className="size-3.5 shrink-0 text-primary" />
          ) : (
            <DownloadIcon aria-hidden="true" className="size-3.5 shrink-0" />
          )}
          {option.status}
        </span>
      )}
    </span>
  );
  const importFile = async (file: File) => {
    setImporting(true);
    setFailed(null);
    try {
      const result = await apiJson<{ id: string }>('/dictation/import', {
        method: 'POST',
        body: file,
      });
      setPicked(result.id);
      await catalogue.refetch();
    } catch (error) {
      setFailed(describeError(error));
    } finally {
      setImporting(false);
    }
  };
  const pick = (id: string) => {
    if (id !== 'import') {
      setPicked(id);
      setFailed(null);
      return;
    }
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = '.gguf';
    input.onchange = () => {
      if (input.files?.[0]) void importFile(input.files[0]);
    };
    input.click();
  };
  const activate = async (model: DictationModel) => {
    setFailed(null);
    setActivating(true);
    try {
      // A no must leave the model in use as it was.
      if (!model.installed && !(await askBeforeDownload(client, [model.repo_id]))) return;
      await apiJson('/dictation/prefs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model_id: model.id, enabled: true }),
      });
      // The download outlives this page, so persist the choice before starting it.
      if (!model.installed) await install.start(model.repo_id, true);
      await refresh();
      setPicked('');
    } catch (error) {
      setFailed(describeError(error));
    } finally {
      setActivating(false);
    }
  };

  if (catalogue.isPending) {
    return (
      <div
        role="status"
        className="border-b border-border/50 px-6 py-4 text-sm text-muted-foreground"
      >
        {t('preferences.loading')}
      </div>
    );
  }

  // A list that never arrived says nothing about which models are installed.
  if (catalogue.isError && !catalogue.data) {
    return (
      <div className="border-b border-border/50 px-6 py-4">
        <LoadFailed retry={() => void catalogue.refetch()} />
      </div>
    );
  }

  if (catalogue.isError || !catalogue.data?.engine_available || !primary) {
    return (
      <div className="flex flex-wrap items-center gap-3 border-b border-border/50 px-6 py-4 text-sm">
        <span>{t('asr_missing.message')}</span>
        <Link
          to="/settings/models/$family"
          params={{ family: 'dictation' }}
          className={buttonVariants({ size: 'sm' })}
        >
          {t('modelSettings.models')}
        </Link>
        <AgentFixButton request="Restore local dictation readiness. Diagnose the unavailable model catalogue or runtime, then install and activate the best supported dictation model through VoiceStudio's supported setup interfaces." />
      </div>
    );
  }

  return (
    <div className="w-full min-w-0 space-y-3 text-start">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-[min(14rem,100%)] flex-1">
          <SearchableSelect
            menuPortal
            ariaLabel={t('sidebarTools.modelLabel')}
            value={primary.id}
            onChange={pick}
            buttonClassName={
              compact && primary.installed && !importing
                ? 'rounded-lg border border-border bg-muted/20 px-3 h-8 hover:bg-muted/60'
                : 'rounded-xl border border-border bg-muted/30 px-4 py-3 hover:bg-muted/60 focus-visible:ring-2 focus-visible:ring-primary'
            }
            disabled={activating || installing || importing || disabled}
            options={
              catalogue.data.can_import
                ? [
                    ...options,
                    {
                      value: 'import',
                      label: t('asr_missing.add_file'),
                      title: t('asr_missing.add_file'),
                      detail: 'GGUF',
                      variant: '',
                      installed: false,
                      status: '',
                    },
                  ]
                : options
            }
            renderValue={(option: Option) =>
              importing ? (
                t('preferences.loading')
              ) : (
                <span className="flex min-w-0 items-center gap-3">
                  {!compact && (
                    <LanguagesIcon aria-hidden="true" className="size-5 shrink-0 text-primary" />
                  )}
                  <span className="min-w-0 flex-1">
                    {renderModel(option, compact && primary.installed)}
                  </span>
                </span>
              )
            }
            renderOption={(option: Option) => renderModel(option)}
          />
        </div>
        {!installing && !importing && !(ready && primary.id === currentId && primary.installed) && (
          <Button
            className="h-auto min-h-8 max-w-full whitespace-normal"
            disabled={activating || disabled}
            onClick={() => void activate(primary)}
          >
            {primary.installed ? <CheckIcon /> : <DownloadIcon />}
            {t(primary.installed ? 'asr_missing.use' : 'asr_missing.download', {
              label: primary.label,
            })}
          </Button>
        )}
      </div>
      {install.view && install.view.stage !== 'ready' && (
        <InstallProgress
          view={install.view}
          name={activeModel?.label}
          busy={install.busy}
          onCancel={() => void install.cancel()}
          onRetry={() => void install.retry()}
          onDismiss={install.view.stage === 'failed' ? install.dismiss : undefined}
        />
      )}
      {install.view?.stage === 'failed' && !install.view.problem && (
        <AgentFixButton
          request={`Restore local dictation readiness after the selected model install failed: ${install.view.detail ?? install.view.reason ?? ''}`}
        />
      )}
      {failed && (
        <div role="alert" className="flex flex-wrap items-center gap-2 text-xs text-destructive">
          <span className="min-w-0 flex-1">
            {t('asr_missing.install_failed', { message: failed })}
          </span>
          <AgentFixButton
            request={`Restore local dictation readiness after the selected model install failed: ${failed}`}
          />
        </div>
      )}
    </div>
  );
}
