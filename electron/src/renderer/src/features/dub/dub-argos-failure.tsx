import { Link } from '@tanstack/react-router';
import { DownloadIcon, LanguagesIcon, RotateCcwIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { PipelineFailure } from '@/components/pipeline-failure';
import { Button } from '@/components/ui/button';
import { useSelection } from '@/features/settings/model-list/use-engine-select';
import { useTranslationEngines } from '@/features/settings/translation-settings';
import { ApiError, apiJson, describeError } from '@/lib/api/client';
import type { EngineSelectionResult } from '@/lib/engine-selection-feedback';
import { setDubQuality, type DubSession } from './dub-session';

/**
 * The backend answers 422 when Argos itself cannot translate this pair: trying
 * again never helps. An unknown source language is a 422 no other engine solves.
 */
function unsupportedByArgos(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 422) return false;
  const detail = error.payload?.detail as { code?: string } | string | null | undefined;
  return typeof detail !== 'object' || detail?.code !== 'source_language_required';
}

/** Why Argos is not ready, with the step that fixes it: another try, or NLLB (#5029). */
export function DubArgosFailure({
  error,
  locked,
  quality,
  retry,
}: {
  error: unknown;
  locked: boolean;
  quality: DubSession['quality'];
  retry: () => void;
}) {
  const { t } = useTranslation();
  const engines = useTranslationEngines();
  const selection = useSelection('translation', ['translation-engines', 'performance-profile']);
  const nllb =
    unsupportedByArgos(error) && engines.data?.engines.find((engine) => engine.id === 'nllb');
  let action = (
    <Button size="xs" variant="ghost" onClick={retry}>
      <RotateCcwIcon />
      {t('backend.retry')}
    </Button>
  );
  if (nllb && (nllb.ready ?? nllb.installed)) {
    action = (
      <Button
        size="xs"
        variant="outline"
        disabled={locked || selection.busy}
        onClick={() =>
          void selection.run(async () => {
            const result = await apiJson<EngineSelectionResult>('/engines/translation/select', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ engine_id: nllb.id }),
            });
            // An agent would keep translating instead of the engine chosen here.
            if (quality === 'agent') setDubQuality('fast');
            return result;
          })
        }
      >
        <LanguagesIcon />
        {t('asr_missing.use', { label: 'NLLB' })}
      </Button>
    );
  } else if (nllb) {
    action = (
      <Button
        size="xs"
        variant="outline"
        nativeButton={false}
        render={<Link to="/settings/models/$family" params={{ family: 'translation' }} />}
      >
        <DownloadIcon />
        {t('modelMaintenance.install')} · NLLB
      </Button>
    );
  }
  return (
    <PipelineFailure
      className="text-xs"
      fallback={selection.failed ?? describeError(error)}
      action={action}
    />
  );
}
