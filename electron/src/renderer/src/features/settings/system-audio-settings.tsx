import { AudioLinesIcon } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { getBridge } from '@/components/bridge';
import { Switch } from '@/components/ui/switch';
import { systemAudioUnavailableKey, type SystemAudioSupport } from '@/lib/audio/recorder';
import { SettingsRow, SettingsSection } from './settings-layout';

/**
 * Opt-in system-audio source for voice-clone recording (#4707). Desktop only:
 * the main process owns the choice and refuses capture while it is off.
 */
export function SystemAudioSettings() {
  const { t } = useTranslation();
  const [state, setState] = useState<{ enabled: boolean; support: SystemAudioSupport } | null>(
    null,
  );
  // Last value main confirmed: a failed save rolls back to it.
  const confirmed = useRef(false);

  useEffect(() => {
    const recording = getBridge()?.recording;
    if (!recording?.getSystemAudioEnabled) return;
    let live = true;
    Promise.all([recording.getSystemAudioEnabled(), recording.systemAudioSupport()])
      .then(([enabled, support]) => {
        if (!live) return;
        confirmed.current = enabled;
        setState({ enabled, support });
      })
      .catch(() => live && setState(null));
    return () => {
      live = false;
    };
  }, []);

  if (!state) return null;

  const change = (next: boolean) => {
    setState({ ...state, enabled: next });
    getBridge()!
      .recording!.setSystemAudioEnabled(next)
      .then((enabled) => {
        confirmed.current = enabled;
        setState((current) => current && { ...current, enabled });
      })
      .catch(() => {
        setState((current) => current && { ...current, enabled: confirmed.current });
        toast.error(t('settings.save_failed'));
      });
  };
  const unavailableKey = systemAudioUnavailableKey(state.support);

  return (
    <SettingsSection collapsible icon={AudioLinesIcon} title={t('recording.source_system')}>
      <SettingsRow
        id="system-audio-recording"
        title={t('recording.system_audio_setting')}
        description={t(unavailableKey ?? 'recording.system_audio_setting_desc')}
      >
        <Switch
          checked={state.enabled}
          // A choice saved earlier can still be switched off.
          disabled={Boolean(unavailableKey) && !state.enabled}
          aria-label={t('recording.system_audio_setting')}
          onCheckedChange={change}
        />
      </SettingsRow>
    </SettingsSection>
  );
}
