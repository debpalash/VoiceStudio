import { toast } from 'sonner';
import { tr } from '@/lib/i18n-text';

export function announceSpeechReview(value: unknown) {
  if (!value || typeof value !== 'object') return;
  const { quality, checked, flagged, replaced, skipped, voice_checked } = value as Record<
    string,
    unknown
  >;
  const count = (n: unknown): n is number =>
    typeof n === 'number' && Number.isSafeInteger(n) && n >= 0;
  if (
    !count(checked) ||
    !count(flagged) ||
    !count(skipped) ||
    !count(replaced) ||
    flagged > checked ||
    replaced > checked
  )
    return;
  const parts: string[] = [];
  if (checked && count(quality) && quality <= 100)
    parts.push(`${tr('performanceProfile.quality')} · ${quality}/100`);
  if (checked && count(voice_checked) && voice_checked <= checked)
    parts.push(`${tr('nav.voice')} · ${voice_checked}/${checked}`);
  if (flagged) parts.push(tr('dub.qc_result', { flagged, total: checked }));
  if (replaced) parts.push(`${tr('audiobook.retaken')} ${replaced}`);
  if (skipped) parts.push(`${tr('audiobook.skipped')} ${skipped}`);
  if (parts.length) toast.info(parts.join(' · '));
}
