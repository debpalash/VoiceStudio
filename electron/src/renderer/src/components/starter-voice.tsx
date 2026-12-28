import { useRef } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { CheckIcon, DownloadIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { InstallProgress } from '@/components/model-install-progress';
import { useEngineSelect } from '@/features/settings/model-list/use-engine-select';
import { useEngines } from '@/hooks/use-engines';
import { useModelInstall } from '@/hooks/use-model-install';
import { fmtGb } from '@shared/components/settings/models/format';

const STARTER_ENGINE = 'kittentts';
const STARTER_REPO = 'KittenML/kitten-tts-mini-0.8';
const STARTER_GB = 0.08;

/**
 * A small voice that lets someone finish setup without waiting for the main
 * model. The main model takes over by itself once it has downloaded
 * (`replace_starter_voice` in the backend).
 */
export function StarterVoice() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const { data, activeTts } = useEngines();
  const { busy, failed, select } = useEngineSelect('tts');
  // The engine in use when the small voice was asked for; empty when nobody asked.
  const askedFrom = useRef<string | undefined>(undefined);
  const activate = async () => {
    await select(STARTER_ENGINE);
    await client.invalidateQueries({ queryKey: ['setup-status'] });
  };
  const install = useModelInstall(STARTER_REPO, {
    onReady: () => {
      const from = askedFrom.current;
      askedFrom.current = undefined;
      // Another engine picked meanwhile is the newer choice.
      if (from !== undefined && from === (activeTts?.id ?? '')) void activate();
    },
    onFailed: () => {
      askedFrom.current = undefined;
    },
  });
  const begin = () => {
    askedFrom.current = activeTts?.id ?? '';
    void install.start();
  };
  const engine = data?.tts?.backends?.find((backend) => backend.id === STARTER_ENGINE);
  if (!engine?.available || engine.routing_status === 'unavailable') return null;
  const inUse = activeTts?.id === STARTER_ENGINE;
  const view = install.view;
  const following = view && view.stage !== 'ready' && view.stage !== 'cancelled';
  return (
    <section
      aria-label={t('setup.starter_title')}
      className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border/50 bg-card/20 p-4"
    >
      <div className="min-w-0 flex-1 basis-64 space-y-1">
        <h3 className="text-sm font-medium">{t('setup.starter_title')}</h3>
        <p className="text-xs leading-relaxed text-muted-foreground">
          {t(inUse ? 'setup.starter_ready' : 'setup.starter_body')}
        </p>
        <p className="text-xs text-muted-foreground">
          {['KittenTTS', fmtGb(STARTER_GB), 'Apache-2.0'].join(' · ')}
        </p>
        {failed && (
          <p role="alert" className="text-xs text-destructive">
            {failed}
          </p>
        )}
      </div>
      {inUse ? (
        <CheckIcon aria-hidden="true" className="size-4 text-primary" />
      ) : following ? (
        <InstallProgress
          className="min-w-48 flex-1"
          view={view}
          busy={install.busy}
          onCancel={() => {
            askedFrom.current = undefined;
            void install.cancel();
          }}
          onRetry={begin}
          onDismiss={view.stage === 'failed' ? install.dismiss : undefined}
        />
      ) : (
        <Button
          variant="outline"
          className="h-auto min-h-8 max-w-full whitespace-normal py-1.5"
          disabled={busy || install.busy || install.active}
          onClick={begin}
        >
          <DownloadIcon />
          {t('setup.starter_action')}
        </Button>
      )}
    </section>
  );
}
