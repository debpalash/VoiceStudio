import { useTranslation } from 'react-i18next';
import { getBridge } from '@/components/bridge';
import { brandIcon } from '@/lib/brand';
import { ModelCredits } from './model-credits';
import { SettingsRow, SettingsSection } from './settings-layout';

export function AboutSettings() {
  const { t } = useTranslation();
  const bridge = getBridge();
  return (
    <>
      <SettingsSection title={t('about.title')}>
        <SettingsRow id="about-app" title={t('about.app')}>
          <span className="inline-flex items-center gap-2 text-sm font-medium" translate="no">
            <img src={brandIcon} alt="" className="size-5" />
            VoiceStudio
          </span>
        </SettingsRow>
        <SettingsRow id="about-version" title={t('about.version')}>
          <span className="font-mono text-xs">
            {bridge?.app.version ?? __APP_VERSION__} ({__BUILD_COMMIT__})
          </span>
        </SettingsRow>
      </SettingsSection>
      <ModelCredits />
    </>
  );
}
