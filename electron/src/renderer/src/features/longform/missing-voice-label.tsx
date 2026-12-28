import { createContext, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useProfiles } from '@/hooks/use-profiles';

/**
 * What to show for a saved voice that cannot be named because the voice list
 * has not arrived. Null once it has: a voice not in it is then unavailable.
 */
export const MissingVoiceLabel = createContext<string | null>(null);

export function MissingVoiceLabels({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const voices = useProfiles();
  const label = voices.data
    ? null
    : voices.isError
      ? '—'
      : voices.isPending
        ? t('common.loading')
        : null;
  return <MissingVoiceLabel.Provider value={label}>{children}</MissingVoiceLabel.Provider>;
}
