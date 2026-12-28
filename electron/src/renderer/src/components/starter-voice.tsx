import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { CheckIcon, DownloadIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { InstallProgress } from '@/components/model-install-progress';
import { useEngineSelect } from '@/features/settings/model-list/use-engine-select';
import { useEngines } from '@/hooks/use-engines';
import { useModelInstall } from '@/hooks/use-model-install';

const STARTER_ENGINE = 'kittentts';
const STARTER_REPO = 'KittenML/kitten-tts-mini-0.8';

/**
 * A small voice that lets someone finish setup without waiting for the main
 * model. A bigger pack downloaded later takes over by itself: the performance
 * profile prefers the cloning engine once its model is there.
 */
export function StarterVoice() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const { data, activeTts } = useEngines();
  const { busy, failed, select } = useEngineSelect('tts');
  const [chosen, setChosen] = useState(false);
  const activate = async () => {
    await select(STARTER_ENGINE);
    await client.invalidateQueries({ queryKey: ['setup-status'] });
  };
  const install = useModelInstall(STARTER_REPO, {
    onReady: () => {
      if (chosen) void activate();
    },
  });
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
        <p className="text-xs text-muted-foreground">KittenTTS · 80 MB · Apache-2.0</p>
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
          onCancel={() => void install.cancel()}
          onRetry={() => void install.retry()}
          onDismiss={view.stage === 'failed' ? install.dismiss : undefined}
        />
      ) : (
        <Button
          variant="outline"
          className="h-auto min-h-8 max-w-full whitespace-normal py-1.5"
          disabled={busy || install.busy || install.active}
          onClick={() => {
            setChosen(true);
            void install.start();
          }}
        >
          <DownloadIcon />
          {t('setup.starter_action')}
        </Button>
      )}
    </section>
  );
}
