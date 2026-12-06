import {
  BabyIcon,
  HourglassIcon,
  MapPinIcon,
  MegaphoneIcon,
  PartyPopperIcon,
  SparklesIcon,
  WindIcon,
  type LucideIcon,
} from 'lucide-react';
import type { TFunction } from 'i18next';

/**
 * Every voice-design preset has an icon of its own, so wherever presets are
 * listed (Design, Cast, Batch) they read as one set, drawn in the app's icon
 * style rather than as emoji.
 */
export const PRESET_ICONS: Record<string, LucideIcon> = {
  narrator: MegaphoneIcon,
  excited_child: BabyIcon,
  anxious_whisper: WindIcon,
  surprised_woman: PartyPopperIcon,
  elderly_story: HourglassIcon,
  sichuan: MapPinIcon,
};
export const presetIcon = (id: string): LucideIcon => PRESET_ICONS[id] ?? SparklesIcon;

/** A label without emoji: older catalogs and saved names may still carry one. */
export function plainLabel(label: string): string {
  return label.replace(/[\p{Extended_Pictographic}\u{FE0F}\u{200D}]/gu, '').trim();
}

/** A preset's name in the interface language, without emoji. */
export const presetLabel = (t: TFunction, id: string, fallback?: string) =>
  plainLabel(t(`clone.preset_${id}`, { defaultValue: fallback ?? id }));
