import { CaramelPreview } from '@/features/clone/caramel-sample';
import { useContext, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { engineFamilyState, useEngines } from '@/hooks/use-engines';
import { describeError } from '@/lib/api/client';
import type { EngineBackend, EngineFamilyState, TtsEngineJob } from '@/lib/api/types';
import { EngineInstall } from '../engine-install';
import { AUDIOCPP_TTS_ENGINES, AudioCppRuntimeInstall } from '../audiocpp-runtime-install';
import { EngineLicense, licensedEngine } from '../engine-license';
import { EngineHealth } from '../engine-health';
import { ModelLicense } from '../model-license';
import { useModelCatalogue, type CatalogueModel } from '../model-catalogue-query';
import { familyIcons } from '../model-family';
import { SettingsActionError } from '../settings-action-error';
import {
  FASTER_WHISPER_ENGINES,
  familyModels,
  modelSearchText,
  modelsForEngine,
  selectableAsrModel,
  unclaimedModels,
} from './linking';
import { useModelOps, type ModelOps } from './model-ops';
import { describeJob } from './model-job';
import { SettingsPageTitleContext, SettingsRow } from '../settings-layout';
import { Switch } from '@/components/ui/switch';
import { setSpeechToText } from '@/lib/speech-to-text';
import { modelRowActions, weightDownload } from './model-actions';
import { ModelFailure, ModelGatedAccess } from './model-notices';
import { ModelLine, SelectButton, modelFamilyItem } from './model-line';
import { DeviceChip, RecommendedBadge, StatusBadge, ActiveBadge } from './badges';
import { EngineDetails, ModelCount } from './engine-details';
import { FamilyList } from './family-list';
import type { FamilyItem } from './family-row';
import { useEngineSelect } from './use-engine-select';
import { GGUF_ENGINE, GgufQuantPicker } from './gguf-quant-picker';
import { GgufSelfTest } from './gguf-self-test';
import {
  asrSetupHint,
  engineUnavailableReason,
  GENERIC_ENGINE_UNAVAILABLE,
} from './engine-guidance';
import { LocalModelPath } from './local-model-path';

type Family = 'tts' | 'asr';

const JOB_LABELS = {
  voice_cloning: 'nav.clone',
  voice_design: 'nav.design',
  expressive: 'cloneEmotion.title',
  cpu: 'settings.device_family_cpu',
} satisfies Record<TtsEngineJob, string>;

interface Context {
  browsing: boolean;
  family: Family;
  state: EngineFamilyState;
  models: CatalogueModel[];
  ops: ModelOps;
  select: ReturnType<typeof useEngineSelect>;
  t: TFunction;
}

/** The model id `/engines/select` accepts for this engine, if it takes one. */
function modelChoice(ctx: Context, engine: EngineBackend, model: CatalogueModel) {
  const curated = engine.curated_models?.find((choice) => choice.repo_id === model.repo_id);
  if (curated) return { id: curated.key, keys: [curated.key, curated.repo_id] };
  if (
    ctx.family === 'asr' &&
    FASTER_WHISPER_ENGINES.has(engine.id) &&
    selectableAsrModel(model.repo_id)
  )
    return { id: model.repo_id, keys: [model.repo_id] };
  return null;
}

function engineSummary(ctx: Context, engine: EngineBackend, active: boolean) {
  if (engine.local_install_required && !engine.available)
    return ctx.t('engines.localInstallRequired');
  if (!engine.available) {
    const reason = engineUnavailableReason(engine.reason, ctx.t);
    const hint = ctx.family === 'asr' ? asrSetupHint(engine, ctx.t) : engine.install_hint;
    const setup =
      engine.id === 'gpt-sovits' && hint === 'External API server — start api_v2.py on port 9880'
        ? ctx.t('engines.startGptSovitsServer', { file: 'api_v2.py', port: '9880' })
        : hint;
    if (engine.reason === GENERIC_ENGINE_UNAVAILABLE && setup) return setup;
    return reason || setup || engine.hint || undefined;
  }
  if (active && ctx.state.active_model) {
    const model = ctx.models.find(
      (item) =>
        item.repo_id === ctx.state.active_model ||
        engine.curated_models?.some(
          (choice) => choice.key === ctx.state.active_model && choice.repo_id === item.repo_id,
        ),
    );
    return model?.label ?? ctx.state.active_model;
  }
  return engine.hint || undefined;
}

function engineItem(ctx: Context, engine: EngineBackend): FamilyItem {
  const { t, ops, select } = ctx;
  const active = ctx.state.active === engine.id;
  const linked = modelsForEngine(engine.id, ctx.models, engine.curated_models);
  const single = linked.length === 1 ? linked[0] : undefined;
  const licenseId = licensedEngine(engine.id, engine.license_required, engine.license_accepted);
  const engineSelect = engine.available ? (
    <SelectButton
      active={active}
      disabled={select.busy}
      onSelect={() => void select.select(engine.id)}
    />
  ) : null;
  const singleInfo = single ? describeJob(single, ops) : undefined;
  const device =
    ctx.browsing &&
    !['unknown', 'unavailable'].includes(engine.routing_status ?? '') &&
    !['unknown', 'network'].includes(engine.effective_device ?? '')
      ? engine.effective_device
      : undefined;
  // The button names the torch the installer pins. On Windows that is CPU
  // even when this engine's badge still says AMD ROCm (#4827).
  const installDevice =
    ctx.browsing && engine.install_device && !['unknown', 'network'].includes(engine.install_device)
      ? engine.install_device
      : device;
  const reason = engine.routing_reason;
  const runtimeInstaller =
    !engine.available &&
    !licenseId &&
    (engine.one_click_install || AUDIOCPP_TTS_ENGINES.has(engine.id));
  const combinedWeights =
    ctx.browsing && runtimeInstaller && single && singleInfo
      ? weightDownload(single, singleInfo, ops)
      : undefined;
  const setup: ReactNode = engine.available ? (
    engine.one_click_install ? (
      <EngineInstall id={engine.id} name={engine.display_name} repairOnly />
    ) : null
  ) : licenseId ? (
    <EngineLicense id={licenseId} name={engine.display_name} />
  ) : engine.one_click_install ? (
    <EngineInstall
      id={engine.id}
      device={installDevice}
      reason={reason}
      weights={combinedWeights}
    />
  ) : AUDIOCPP_TTS_ENGINES.has(engine.id) ? (
    <AudioCppRuntimeInstall device={device} reason={reason} weights={combinedWeights} />
  ) : null;
  const modelControls =
    single && singleInfo
      ? modelRowActions({
          model: single,
          info: singleInfo,
          ops,
          engineWeights: true,
          device,
          reason,
          select: engineSelect,
        })
      : null;
  const fallbackNote =
    engine.available && engine.routing_status === 'cpu_fallback' ? engine.routing_reason : null;
  const setupHint =
    !engine.local_install_required && !engine.setup_snippet && !engine.docs_url
      ? ctx.family === 'asr'
        ? asrSetupHint(engine, t)
        : engine.install_hint
      : undefined;
  const summary = engineSummary(ctx, engine, active);
  const setupSummary =
    !engine.available &&
    (Boolean(engine.setup_snippet) ||
      (Boolean(engine.docs_url) && engine.reason !== GENERIC_ENGINE_UNAVAILABLE) ||
      AUDIOCPP_TTS_ENGINES.has(engine.id));
  const detail = engine.available ? fallbackNote : setupHint || summary;
  const details = (
    <EngineDetails
      setupSummary={setupSummary ? summary : undefined}
      detail={detail !== summary ? detail : undefined}
      snippet={engine.available ? null : engine.setup_snippet}
      docsUrl={engine.docs_url}
      tools={
        <>
          {engine.id === GGUF_ENGINE && engine.available && <GgufQuantPicker />}
          {engine.id === GGUF_ENGINE && engine.available && <GgufSelfTest />}
          <LocalModelPath family={ctx.family} engineId={engine.id} />
          <EngineHealth
            id={engine.id}
            available={engine.available}
            isolationMode={engine.isolation_mode}
          />
        </>
      }
    />
  );
  const hosted =
    linked.length > 1
      ? linked.map((model) => {
          const choice = modelChoice(ctx, engine, model);
          const modelActive =
            active && Boolean(choice?.keys.includes(ctx.state.active_model ?? ''));
          return {
            repo: model.repo_id,
            content: (
              <ModelLine
                key={model.repo_id}
                device={device}
                reason={reason}
                model={model}
                ops={ops}
                active={modelActive}
                anchorId={`engine-${engine.id}-model-${model.repo_id.replaceAll('/', '-')}`}
                select={
                  choice && engine.available ? (
                    <SelectButton
                      active={modelActive}
                      disabled={select.busy}
                      onSelect={() => void select.select(engine.id, choice.id)}
                    />
                  ) : undefined
                }
              />
            ),
          };
        })
      : undefined;
  return {
    key: 'engine:' + engine.id,
    anchorId: 'engine-' + engine.id,
    name: engine.display_name,
    summary,
    summaryInDetails: setupSummary,
    badges: (
      <>
        {active && <ActiveBadge />}
        {linked.some((model) => model.curated) && <RecommendedBadge />}
        {single && (
          <ModelLicense
            repoId={single.repo_id}
            label={single.label}
            info={single.license_info}
            acceptance={single.license_acceptance}
            dependencies={single.license_dependencies}
          />
        )}
        {!engine.available && (
          <StatusBadge tone="muted" title={engineUnavailableReason(engine.reason, t) || undefined}>
            {t('modelSettings.unavailable')}
          </StatusBadge>
        )}
      </>
    ),
    meta: (
      <>
        {linked.length > 1 && (
          <ModelCount
            installed={linked.filter((model) => model.installed).length}
            total={linked.length}
          />
        )}
        <DeviceChip
          device={engine.effective_device}
          title={
            engine.routing_status === 'unknown'
              ? t('common.unknown')
              : engine.routing_reason || engine.routing_status
          }
        />
      </>
    ),
    headerActions: (
      <>
        {!engine.available && setup}
        {!combinedWeights && modelControls?.header}
      </>
    ),
    actions: (
      <>
        {active && engine.id === 'caramel-2' && <CaramelPreview />}
        {engine.available && setup}
        {modelControls?.details}
        {(!single || !single.installed) && engineSelect}
      </>
    ),
    notices:
      single && singleInfo && ((single.gated && !single.installed) || singleInfo.failed) ? (
        <>
          <ModelGatedAccess model={single} ops={ops} info={singleInfo} />
          <ModelFailure model={single} ops={ops} info={singleInfo} />
        </>
      ) : undefined,
    body: details,
    hosted,
    defaultOpen: active && linked.length > 1,
    jobActive: linked.some((model) => describeJob(model, ops).downloading),
    search: [engine.display_name, engine.id, engine.hint, engine.reason],
    childSearch: linked.map(modelSearchText),
    rank: {
      active,
      ready: engine.available,
      recommended: linked.some((model) => model.curated || model.required),
    },
    folded:
      !engine.available &&
      !engine.one_click_install &&
      !licenseId &&
      linked.length > 0 &&
      linked.every((model) => model.supported === false),
  };
}

function standaloneItem(ctx: Context, model: CatalogueModel): FamilyItem {
  const activeBackend = ctx.state.active;
  const selectable = ctx.family === 'asr' && selectableAsrModel(model.repo_id);
  const active = ctx.state.active_model === model.repo_id;
  return modelFamilyItem({
    model,
    ops: ctx.ops,
    active,
    select: selectable ? (
      <SelectButton
        active={active}
        disabled={ctx.select.busy}
        onSelect={() =>
          void ctx.select.select(
            activeBackend === 'faster-whisper-isolated' ? activeBackend : 'faster-whisper',
            model.repo_id,
          )
        }
      />
    ) : undefined,
  });
}

function SpeechToTextSwitch({ enabled }: { enabled: boolean }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const change = async (next: boolean) => {
    setBusy(true);
    try {
      await setSpeechToText(next, client);
    } catch (error) {
      toast.error(describeError(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <SettingsRow id="asr-enabled" title={t('modelSettings.asr_enabled')}>
      <Switch
        aria-labelledby="asr-enabled"
        checked={enabled}
        disabled={busy}
        onCheckedChange={(next) => void change(next)}
      />
    </SettingsRow>
  );
}

/** Settings -> Models -> TTS / ASR: engines with their models, in one list. */
export function EngineFamilyList({ family, footer }: { family: Family; footer?: ReactNode }) {
  const { t } = useTranslation();
  const browsing = useContext(SettingsPageTitleContext) !== null;
  const engines = useEngines();
  const catalogue = useModelCatalogue();
  const ops = useModelOps();
  const select = useEngineSelect(family);
  // A payload without this family lists no engines; its models still show.
  const state =
    engineFamilyState(engines.data, family) ??
    (engines.data ? { active: null, backends: [] } : undefined);
  const models = familyModels(catalogue.data?.models, family);
  const [selectedJob, setSelectedJob] = useState<TtsEngineJob | null>(null);
  const availableJobs =
    family === 'tts'
      ? (Object.keys(JOB_LABELS) as TtsEngineJob[]).filter((job) =>
          state?.backends.some((engine) => engine.capabilities?.jobs.includes(job)),
        )
      : [];
  const job = selectedJob && availableJobs.includes(selectedJob) ? selectedJob : null;
  const jobFilters = browsing && availableJobs.length > 0;
  const activeJob = jobFilters ? job : null;
  let items: FamilyItem[] | undefined;
  if (state) {
    const ctx: Context = { browsing, family, state, models, ops, select, t };
    const claimed = state.backends.flatMap((engine) =>
      modelsForEngine(engine.id, models, engine.curated_models),
    );
    items = [
      ...state.backends
        .filter((engine) => !activeJob || engine.capabilities?.jobs.includes(activeJob))
        .map((engine) => engineItem(ctx, engine)),
      ...(!activeJob
        ? unclaimedModels(models, claimed).map((model) => standaloneItem(ctx, model))
        : []),
    ];
  }
  return (
    <>
      <FamilyList
        title={t('engineSidebar.' + family)}
        icon={familyIcons[family]}
        items={items}
        header={
          jobFilters ? (
            <div className="flex flex-wrap gap-2 px-4 py-2">
              {availableJobs.map((option) => (
                <Button
                  key={option}
                  size="xs"
                  variant={activeJob === option ? 'secondary' : 'outline'}
                  aria-pressed={activeJob === option}
                  onClick={() => setSelectedJob(activeJob === option ? null : option)}
                >
                  {t(JOB_LABELS[option])}
                </Button>
              ))}
            </div>
          ) : family === 'asr' && state?.enabled !== undefined ? (
            <SpeechToTextSwitch enabled={state.enabled} />
          ) : undefined
        }
        error={
          engines.isError ? (
            <SettingsActionError
              className="m-4"
              title={t('modelSettings.failed')}
              detail={describeError(engines.error)}
              action={
                <Button size="xs" variant="ghost" onClick={() => engines.retry()}>
                  {t('backend.retry')}
                </Button>
              }
            />
          ) : undefined
        }
        footer={
          <>
            {select.failed && (
              <SettingsActionError
                className="m-4"
                title={t('modelSettings.failed')}
                detail={select.failed}
                onDismiss={select.clearFailure}
              />
            )}
            {ops.failed && (
              <p role="alert" className="px-4 py-3 text-sm text-destructive">
                {t('modelMaintenance.failed')}
              </p>
            )}
            {footer}
          </>
        }
      />
      {ops.confirmDialog}
    </>
  );
}
