import { Link } from '@tanstack/react-router';
import { DownloadIcon, LanguagesIcon, RotateCcwIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { PipelineFailure } from '@/components/pipeline-failure';
import { Button } from '@/components/ui/button';
import { useSelection } from '@/features/settings/model-list/use-engine-select';
import { useTranslationEngines } from '@/features/settings/translation-settings';
import { apiJson, describeError } from '@/lib/api/client';
import type { EngineSelectionResult } from '@/lib/engine-selection-feedback';

/** The backend answers 422 when Argos itself cannot translate this pair: trying again never helps. */
const UNSUPPORTED = 422;

/** Why Argos is not ready, with the step that fixes it: another try, or NLLB (#5029). */
export function DubArgosFailure({
  error,
  locked,
  retry,
}: {
  error: unknown;
  locked: boolean;
  retry: () => void;
}) {
  const { t } = useTranslation();
  const engines = useTranslationEngines();
  const selection = useSelection('translation', ['translation-engines', 'performance-profile']);
  const unsupported = (error as { status?: number } | null)?.status === UNSUPPORTED;
  const nllb = unsupported && engines.data?.engines.find((engine) => engine.id === 'nllb');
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
          void selection.run(() =>
            apiJson<EngineSelectionResult>('/engines/translation/select', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ engine_id: nllb.id }),
            }),
          )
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
