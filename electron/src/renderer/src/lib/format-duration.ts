type Translate = (key: string, options?: { value: number }) => string;

/** Compact localized duration such as `2m 7s` or `1h 2m 7s`. */
export function formatCompactDuration(t: Translate, seconds: number): string {
  const total = Number.isFinite(seconds) && seconds > 0 ? Math.round(seconds) : 0;
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remainder = total % 60;
  const parts: string[] = [];
  if (hours > 0) parts.push(t('common.duration_hours', { value: hours }));
  if (minutes > 0) parts.push(t('common.duration_minutes', { value: minutes }));
  if (remainder > 0 || parts.length === 0)
    parts.push(t('common.duration_seconds', { value: remainder }));
  return parts.join(' ');
}
