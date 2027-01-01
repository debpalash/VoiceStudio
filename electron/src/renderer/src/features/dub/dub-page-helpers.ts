import { isTitlePeriod, sentenceEnd } from '@shared/utils/sentenceEnd';

/** Offset to split a cue at, always on a grapheme boundary; -1 when the cue cannot be split. */
export function bestSplitPoint(text: string) {
  const middle = Math.floor(text.length / 2);
  const first = text.length - text.trimStart().length;
  const last = text.trimEnd().length;
  let best = -1;
  let distance = Number.POSITIVE_INFINITY;
  let clear = false;
  for (let index = 0; index < text.length; index += 1) {
    const found = sentenceEnd(text, index);
    if (!found || found.end >= last || (clear && !found.clear)) continue;
    const current = Math.abs(found.end - middle);
    if (current < distance || (found.clear && !clear)) {
      best = found.end;
      distance = current;
      clear = found.clear;
    }
  }
  if (best > 0) return best;
  let afterTitle = -1;
  for (let radius = 0; radius < text.length; radius += 1) {
    for (const index of [middle - radius, middle + radius]) {
      if (index <= first || index >= last || !/\s/.test(text[index])) continue;
      if (!isTitlePeriod(text, index - 1)) return index;
      if (afterTitle < 0) afterTitle = index;
    }
  }
  return afterTitle > 0 ? afterTitle : graphemeBoundaryNear(text, middle);
}

/** Nearest offset to `target` that sits between grapheme clusters, or -1 when the text has none. */
function graphemeBoundaryNear(text: string, target: number) {
  let best = -1;
  let distance = Number.POSITIVE_INFINITY;
  const segmenter = new Intl.Segmenter(undefined, { granularity: 'grapheme' });
  for (const { index } of segmenter.segment(text)) {
    if (index <= 0 || index >= text.length) continue;
    const current = Math.abs(index - target);
    if (current < distance) {
      best = index;
      distance = current;
    }
  }
  return best;
}

/** Selection restricted to cues that still exist, in one pass over the transcript. */
export function pruneSelection(current: Set<string>, segments: { id: string }[]) {
  const live = new Set(segments.map((segment) => segment.id));
  return new Set([...current].filter((id) => live.has(id)));
}

/** True only when every live cue is selected; stale ids never count. */
export function allSegmentsSelected(selected: Set<string>, segments: { id: string }[]) {
  return segments.length > 0 && segments.every((segment) => selected.has(segment.id));
}

/** The narration badge needs at least one source id; `0` must never reach the DOM. */
export function hasNarrationSources(segment: { source_ids?: unknown[] }) {
  return (segment.source_ids?.length ?? 0) > 0;
}

export function fingerprintRevision(values?: Record<string, string>) {
  if (!values) return '';
  let hash = 2166136261;
  for (const [key, value] of Object.entries(values).sort(([left], [right]) =>
    left.localeCompare(right),
  )) {
    const text = `${key}:${value};`;
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index);
      hash = Math.imul(hash, 16777619);
    }
  }
  return (hash >>> 0).toString(36);
}
