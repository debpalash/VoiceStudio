import type { TFunction } from 'i18next';
import type { UseQueryResult } from '@tanstack/react-query';
import type { ModelCatalogueResponse } from '@/features/settings/model-catalogue-query';
import type { DubGuideStep } from './dub-project-guide';
import type { DubSession } from './dub-session';
import type { MultiLanguageTarget } from '@shared/utils/multiLang';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import { buildArgosPackRequest, argosPackQuery } from './argos-packs';
import { useQuery } from '@tanstack/react-query';
import { getDubTranslationError } from './transcript-issues';

export interface DubTranslationReadinessInput {
  engines: UseQueryResult<
    { active: string; sandboxed: boolean; engines: TranslationEngine[] },
    Error
  >;
  batchTargets: MultiLanguageTarget[];
  session: NoInfer<DubSession>;
  batchNeedsTranslation: MultiLanguageTarget[];
  code: string | undefined;
  t: TFunction<'translation', undefined>;
  batchTranslationsReady: boolean;
  readinessMessage: string | undefined;
  guide: {
    completed: boolean[];
    textReady: boolean;
    voiceReady: boolean;
    scriptReady: boolean;
    audioReady: boolean;
    allComplete: boolean;
    next: number;
    nextStep: DubGuideStep;
    running: boolean;
  };
  modelCatalogue: UseQueryResult<ModelCatalogueResponse, Error>;
}

/** Translation engine and language-pack readiness. */
export function useDubTranslationReadiness({
  engines,
  batchTargets,
  session,
  batchNeedsTranslation,
  code,
  t,
  batchTranslationsReady,
  readinessMessage,
  guide,
  modelCatalogue,
}: DubTranslationReadinessInput) {
  const provider = engines.data?.engines.find((item) => item.id === engines.data?.active);
  const argosTargets = batchTargets.map((item) => item.code);
  const needsArgosPackCheck = Boolean(
    provider?.id === 'argos' && session.jobId && session.segments.length,
  );
  const argosPackRequest = buildArgosPackRequest(session, argosTargets);
  const argosPacks = useQuery(argosPackQuery(argosPackRequest, needsArgosPackCheck));
  // Argos normalizes language tags itself (for example cmn-Hans becomes zh).
  // Ask for the batch's exact translation scope so the reply needs no tag matching.
  const batchArgosRequest = buildArgosPackRequest(
    session,
    batchNeedsTranslation.map(({ code }) => code),
  );
  const batchArgosPacks = useQuery(argosPackQuery(batchArgosRequest, needsArgosPackCheck));
  // Retrying one language's failed cues needs only that language's pack.
  const activeArgosPacks = useQuery(
    argosPackQuery(
      buildArgosPackRequest(session, code ? [code] : []),
      needsArgosPackCheck && Boolean(code),
    ),
  );
  const activePackBlocked = Boolean(
    needsArgosPackCheck &&
    code &&
    (activeArgosPacks.isPending ||
      activeArgosPacks.isError ||
      activeArgosPacks.data?.pairs.some((pair) => !pair.installed)),
  );
  const retryTranslationReady = Boolean(
    (provider?.ready ?? provider?.installed) && !activePackBlocked,
  );
  const missingArgosPacks = argosPacks.data?.pairs.filter((pair) => !pair.installed) || [];
  const argosPackBlocked = Boolean(
    needsArgosPackCheck &&
    argosTargets.length &&
    (argosPacks.isPending || argosPacks.isError || missingArgosPacks.length),
  );
  const translationReady = Boolean((provider?.ready ?? provider?.installed) && !argosPackBlocked);
  const batchPackBlocked =
    needsArgosPackCheck &&
    (batchArgosPacks.isPending ||
      batchArgosPacks.isError ||
      batchArgosPacks.data?.pairs.some((pair) => !pair.installed));
  const translationBlock = t('disabledReason.translation_not_ready');
  const batchTranslationBlock =
    batchTargets.length > 1 &&
    !batchTranslationsReady &&
    (!(provider?.ready ?? provider?.installed) || batchPackBlocked)
      ? translationBlock
      : undefined;
  const regenerationBlock =
    readinessMessage ?? (!code ? t('disabledReason.language_required') : undefined);
  const nextStepBlock =
    guide.nextStep === 'audio' && batchTargets.length > 1 ? regenerationBlock : undefined;
  const failedTranslationCount = code
    ? session.segments.filter((segment) => getDubTranslationError(segment, code)).length
    : 0;
  const canRestoreOriginal = session.segments.some(
    (segment) =>
      Boolean(segment.text_original && segment.text_original !== segment.text) ||
      Boolean(segment.translate_error || segment.translate_degraded || segment.translation_skipped),
  );
  const installedAsrModel = modelCatalogue.data?.models.find(
    (model) =>
      model.installed &&
      (model.repo_id.startsWith('Systran/faster-') ||
        model.repo_id === 'deepdml/faster-whisper-large-v3-turbo-ct2'),
  );
  const diarisationModel = modelCatalogue.data?.models.find((model) =>
    ['diarisation', 'diarization'].includes(model.role.toLowerCase()),
  );
  const diarisationReady = Boolean(
    diarisationModel?.installed &&
    diarisationModel.supported !== false &&
    !diarisationModel.incomplete,
  );
  return {
    provider,
    argosPackRequest,
    argosPacks,
    retryTranslationReady,
    missingArgosPacks,
    translationReady,
    translationBlock,
    batchTranslationBlock,
    regenerationBlock,
    nextStepBlock,
    failedTranslationCount,
    canRestoreOriginal,
    installedAsrModel,
    diarisationReady,
  };
}
