import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CpuIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { apiJson } from '@/lib/api/client';
import { SettingsRow, SettingsSection } from './settings-layout';
import { useSettingsAction } from './use-settings-action';

export interface OmniVoiceRunnerState {
  runner: 'pytorch' | 'mlx';
  runners: string[];
  mlx_available: boolean;
  mlx_reason: string | null;
  env_override: boolean;
}

const PATH = '/engines/omnivoice/runner';
const KEY = ['omnivoice-runner'];

/** Choose which runner serves the OmniVoice engine. Hidden unless MLX exists. */
export function OmniVoiceRunner() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const action = useSettingsAction();
  const query = useQuery({
    queryKey: KEY,
    queryFn: ({ signal }) => apiJson<OmniVoiceRunnerState>(PATH, { signal }),
  });
  const state = query.data;
  // No Apple Silicon / mlx-audio: nothing to choose, keep Settings uncluttered.
  if (!state || !state.mlx_available) return null;
  const choose = (runner: string) =>
    action.run(async () => {
      const saved = await apiJson<OmniVoiceRunnerState>(PATH, {
        method: 'POST',
        body: JSON.stringify({ runner }),
      });
      client.setQueryData(KEY, saved);
    });
  return (
    <SettingsSection icon={CpuIcon} title={t('settings.omnivoice_runner_title')}>
      <SettingsRow
        id="omnivoice-runner"
        title={t('settings.omnivoice_runner_title')}
        descriptionOnDemand
        description={t('settings.omnivoice_runner_help')}
      >
        {(['pytorch', 'mlx'] as const).map((value) => (
          <Button
            key={value}
            size="sm"
            variant={state.runner === value ? 'secondary' : 'ghost'}
            aria-pressed={state.runner === value}
            disabled={action.busy || state.env_override}
            onClick={() => void choose(value)}
          >
            {t('settings.omnivoice_runner_' + value)}
          </Button>
        ))}
      </SettingsRow>
      <p className="p-4 text-xs text-muted-foreground">{t('settings.omnivoice_runner_help')}</p>
    </SettingsSection>
  );
}
