// The editing-suite keys of the Stories timeline, and where ↑/↓ step to.

export type TransportAction =
  | 'toggle'
  | 'pause'
  | 'back'
  | 'forward'
  | 'start'
  | 'end'
  | 'skim'
  | 'fit'
  | 'previousLine'
  | 'nextLine'
  | 'mark'
  | 'previousMark'
  | 'nextMark'
  | 'setIn'
  | 'setOut'
  | 'clearRange'
  | 'blade';

/**
 * The editing-suite key for a keydown, or null. Keys typed into a field, or
 * with a modifier held, stay with the field and the app.
 */
export function transportAction(event: {
  key: string;
  target: EventTarget | null;
  altKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
  shiftKey?: boolean;
}): TransportAction | null {
  const target = event.target as HTMLElement | null;
  if (target?.closest?.('input, textarea, select, [contenteditable=""], [contenteditable="true"]'))
    return null;
  // Matched by physical key: on macOS, Option+X types a symbol instead of x.
  const code = (event as { code?: string }).code;
  const letter = code?.startsWith('Key') ? code.slice(3).toLowerCase() : event.key.toLowerCase();
  // Final Cut's Option+X clears the range; Ctrl/⌘+B blades at the playhead.
  if (event.altKey && !event.ctrlKey && !event.metaKey && letter === 'x') return 'clearRange';
  if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && letter === 'b')
    return 'blade';
  if (event.altKey || event.ctrlKey || event.metaKey) return null;
  // A focused button or link already acts on Space.
  if (event.key === ' ' && target?.closest?.('button, a, [role="button"], [role="slider"]'))
    return null;
  // Letters by physical key too, so J/K/L, S, M, I and O work on any keyboard layout.
  switch (letter) {
    case ' ':
      return 'toggle';
    case 'k':
      return 'pause';
    case 'j':
      return 'back';
    case 'l':
      return 'forward';
    case 'home':
      return 'start';
    case 'end':
      return 'end';
    // Final Cut's keys: S turns skimming on or off, Shift+Z fits the story.
    case 's':
      return event.shiftKey ? null : 'skim';
    case 'z':
      return event.shiftKey ? 'fit' : null;
    // ↑/↓ step between edit points (here, line starts), as in Final Cut.
    case 'arrowup':
      return event.shiftKey ? 'previousMark' : 'previousLine';
    case 'arrowdown':
      return event.shiftKey ? 'nextMark' : 'nextLine';
    // M marks the line for review; I and O set the in and out points.
    case 'm':
      return event.shiftKey ? null : 'mark';
    case 'i':
      return event.shiftKey ? null : 'setIn';
    case 'o':
      return event.shiftKey ? null : 'setOut';
    default:
      return null;
  }
}

/** How far into a line ↑ still counts as its start, so ↑ there goes back one more. */
const LINE_START_SLACK = 0.25;
/**
 * The line start ↑ or ↓ moves the playhead to from `time`, or null at either
 * end. Starts are sorted and deduplicated so stacked clips count once.
 */
export function lineStep(starts: readonly number[], time: number, direction: -1 | 1) {
  const sorted = [...new Set(starts)].sort((a, b) => a - b);
  if (direction > 0) return sorted.find((start) => start > time + 0.01) ?? null;
  // The line the playhead is in; right at its start, ↑ goes to the one before.
  // Only that line's start gets the slack, so a short line before it is kept.
  let current = -1;
  for (let i = 0; i < sorted.length && sorted[i] <= time + 0.01; i++) current = i;
  if (current < 0) return null;
  if (time - sorted[current] > LINE_START_SLACK) return sorted[current];
  return current > 0 ? sorted[current - 1] : null;
}

/** Playback speeds L steps through while playing, as in editing suites. */
export const SHUTTLE_RATES = [1, 1.5, 2] as const;
export const JUMP_BACK_SECONDS = 5;
