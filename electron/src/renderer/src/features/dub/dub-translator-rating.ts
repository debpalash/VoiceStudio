/**
 * Typical accuracy of each translator, a rough guide for choosing one: how
 * often its lines need no fixing in a dub, from community comparisons. Real
 * results vary by language pair, so the menu shows a tier first and the
 * number second, and calls it typical.
 */
const ENGINE_ACCURACY: Record<string, number> = {
  argos: 65,
  mymemory: 70,
  nllb: 80,
  google: 85,
  amazon: 86,
  microsoft: 87,
  'google-cloud': 88,
  deepl: 92,
  openai: 90,
};

/** A coding agent translates with the whole script and its glossary in view. */
export const AGENT_ACCURACY = 95;

export type AccuracyTier = 'best' | 'great' | 'good' | 'basic';

export function engineAccuracy(id: string): number | undefined {
  return ENGINE_ACCURACY[id];
}

export function accuracyTier(value: number): AccuracyTier {
  if (value >= 90) return 'best';
  if (value >= 80) return 'great';
  if (value >= 70) return 'good';
  return 'basic';
}

/** Tier colours, quiet enough for a menu: the bar fills, the word stays muted. */
export const TIER_BAR: Record<AccuracyTier, string> = {
  best: 'bg-success',
  great: 'bg-primary',
  good: 'bg-warning',
  basic: 'bg-muted-foreground/60',
};
