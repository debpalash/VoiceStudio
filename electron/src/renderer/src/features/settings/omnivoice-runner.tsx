import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CpuIcon } from 'lucide-react';
import { useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { apiJson } from '@/lib/api/client';
import { SettingsActionError } from './settings-action-error';
import { SettingsRow, SettingsSection } from './settings-layout';
import { useSettingsAction } from './use-settings-action';

export interface OmniVoiceRunnerState {
  runner: 'pytorch' | 'mlx';
  runners: string[];
  mlx_available: boolean;
  /** Why MLX cannot serve OmniVoice now; a code, not a message. */
  mlx_reason: 'unavailable' | 'not_installed' | 'load_failed' | null;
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
  const lastChoice = useRef<string | null>(null);
  const state = query.data;
  if (query.isError && !state) {
    // The status could not be read: say so (with a retry) rather than hide the setting.
    return (
      <SettingsSection icon={CpuIcon} title={t('settings.omnivoice_runner_title')}>
        <div className="p-4">
          <SettingsActionError
            title={t('settings.omnivoice_runner_load_failed')}
            action={
              <Button variant="ghost" size="sm" onClick={() => void query.refetch()}>
                {t('common.retry')}
              </Button>
            }
          />
        </div>
      </SettingsSection>
    );
  }
  // No Apple Silicon / mlx-audio: nothing to choose, keep Settings uncluttered.
  if (!state || !state.mlx_available) return null;
  const choose = (runner: string) =>
    action.run(async () => {
      lastChoice.current = runner;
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
      {state.runner === 'mlx' && state.mlx_reason && (
        <p role="status" className="text-muted-foreground px-4 pb-3 text-sm">
          {t('settings.omnivoice_runner_fallback_' + state.mlx_reason)}
        </p>
      )}
      {action.error && (
        <div className="p-4">
          <SettingsActionError
            title={t('settings.omnivoice_runner_save_failed')}
            action={
              lastChoice.current && (
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={action.busy}
                  onClick={() => void choose(lastChoice.current as string)}
                >
                  {t('common.retry')}
                </Button>
              )
            }
            onDismiss={action.clearError}
          />
        </div>
      )}
    </SettingsSection>
  );
}
