const sentenceEnd = /[.!?\u3002\uff01\uff1f]/;

export function bestSplitPoint(text: string) {
  const middle = Math.floor(text.length / 2);
  let best = -1;
  let distance = Number.POSITIVE_INFINITY;
  for (let index = 0; index < text.length; index += 1) {
    if (!sentenceEnd.test(text[index])) continue;
    const current = Math.abs(index + 1 - middle);
    if (current < distance) {
      best = index + 1;
      distance = current;
    }
  }
  if (best > 0 && best < text.length) return best;
  for (let radius = 0; radius < text.length; radius += 1) {
    for (const index of [middle - radius, middle + radius]) {
      if (index > 0 && index < text.length && /\s/.test(text[index])) return index;
    }
  }
  return middle;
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
