import { useTranslation } from 'react-i18next';
import { LoadFailed } from '@/components/load-failed';
import { useProfiles } from '@/hooks/use-profiles';

/**
 * Beside a voice picker: says that the saved voices could not be loaded and
 * offers a retry. Without it a picker looks as if there were no voices.
 */
export function VoicesFailed() {
  const { t } = useTranslation();
  const profiles = useProfiles();
  if (!profiles.isError || profiles.data) return null;
  return (
    <LoadFailed message={t('pronunciation.voices_error')} retry={() => void profiles.refetch()} />
  );
}
