/**
 * Story import helpers — turn an uploaded file into plain text the editor can
 * auto-cast or split. Pure + testable; the component handles file reading.
 */
import { decode } from 'html-entities';

// SubRip has no escaping, so `2 < 3` or `a<b and c>d` is dialogue. Only exact
// tag shapes are markup: `<i>`, `<c.x>`, `<v Name>`, `<font ...>`, karaoke
// timestamps. Mirrors _SRT_MARKUP_RE in backend/services/srt_parser.py.
const CUE_MARKUP = new RegExp(
  [
    '</?(?:[biu]|c|ruby|rt|rtc|rp)(?:\\.[^\\s.<>]+)*>',
    '<(?:v|lang)(?:\\.[^\\s.<>]+)*[ \\t][^<>\\n]*>',
    '</(?:v|lang)>',
    '<font[ \\t][^<>\\n]*>',
    '</?font>',
    '<(?:\\d+:)?\\d{2}:\\d{2}\\.\\d{3}>',
  ].join('|'),
  'gi',
);
// WebVTT: an unescaped `<` opens a tag. Body excludes `<` so a run of
// unclosed `<` cannot make the scan quadratic. Mirrors _WEBVTT_TAG_RE.
const WEBVTT_TAG = /<[^<>\n]*>/g;
// SubRip/ASS overrides (`{\an8}`, `{\i1}`); the body excludes `{` to stay linear.
const ASS_OVERRIDE = /\{\\[^{}\n]*\}/g;
// `<br>` is a rendered line break, so it separates words instead of vanishing.
const LINE_BREAK = /<br[ \t]*\/?>/gi;
// Mirrored in backend/services/srt_parser.py. Scan tags once, without a
// backtracking body match; rtc may contain rt and nested rtc annotations.
const RUBY_TAG = /<(\/?)(ruby|rt|rtc|rp)(?=[\s.>/])[^<>\n]*>/gi;
const SRT_RUBY_TAG = /^<\/?(?:ruby|rt|rtc|rp)(?:\.[^\s.<>]+)*>$/i;
const TIMESTAMP = /^(?:\d+:)?[0-5]?\d:[0-5]?\d[,.]\d{1,3}$/;
const TIMESTAMP_START = /^(?:\d+:)?[0-5]?\d:[0-5]?\d[,.]\d{1,3}(?:[ \t]|$)/;

/** `text` with each span `re` matches replaced by `sep`. */
function dropMatches(text, re, sep = '') {
  // Slices around each match instead of String#replace: this is TTS text,
  // never HTML, and a tag-pattern replace trips CodeQL's sanitizer queries.
  let out = '';
  let last = 0;
  for (const m of text.matchAll(re)) {
    out += text.slice(last, m.index) + sep;
    last = m.index + m[0].length;
  }
  return out + text.slice(last);
}

/** Decode WebVTT character references without parsing cue text as HTML. */
function unescapeWebVtt(text) {
  return text.includes('&') ? decode(text) : text;
}

function isWebVtt(text) {
  return /^[\uFEFF \t\n]*WEBVTT(?:[ \t\n]|$)/.test(text);
}

function isTimingLine(line) {
  // An arrow in metadata/dialogue is not a cue timestamp.
  const arrow = line.indexOf('-->');
  return (
    arrow >= 0 &&
    TIMESTAMP.test(line.slice(0, arrow).trim()) &&
    TIMESTAMP_START.test(line.slice(arrow + 3).trimStart())
  );
}

/** Keep ruby base text; unclosed annotations end at this cue's boundary. */
function stripRubyAnnotations(text, webvtt) {
  const out = [];
  let annotation = null;
  let depth = 0;
  let rubyDepth = 0;
  let annotationRubyDepth = 0;
  let last = 0;
  for (const match of text.matchAll(RUBY_TAG)) {
    if (annotation === null) out.push(text.slice(last, match.index));
    const tag = match[0];
    if (webvtt || SRT_RUBY_TAG.test(tag)) {
      const name = match[2].toLowerCase();
      const closing = Boolean(match[1]);
      if (name === 'ruby') {
        if (closing) {
          if (rubyDepth === annotationRubyDepth) {
            annotation = null;
            depth = 0;
          }
          rubyDepth = Math.max(0, rubyDepth - 1);
        } else if (!tag.endsWith('/>')) rubyDepth += 1;
      } else if (closing && name === annotation) {
        depth -= 1;
        if (depth === 0) annotation = null;
      } else if (rubyDepth && !closing && !tag.endsWith('/>')) {
        if (annotation === null) {
          annotation = name;
          depth = 1;
          annotationRubyDepth = rubyDepth;
        } else if (name === annotation) depth += 1;
      }
    } else if (annotation === null) out.push(tag);
    last = match.index + tag.length;
  }
  if (annotation === null) out.push(text.slice(last));
  return out.join('');
}

/** Caption markup is not speech: karaoke spans, italics, `<br>`, `{\an8}` alignment. */
function spokenCueText(text, webvtt = false) {
  const spaced = dropMatches(dropMatches(String(text || ''), ASS_OVERRIDE), LINE_BREAK, ' ');
  const stripped = dropMatches(
    stripRubyAnnotations(spaced, webvtt),
    webvtt ? WEBVTT_TAG : CUE_MARKUP,
  );
  const spoken = webvtt ? unescapeWebVtt(stripped) : stripped;
  return spoken.replace(/[^\S\n]+/g, ' ').trim();
}

/** Split a file header that runs straight into its first cue (no blank line). */
function splitHeaderCue(block) {
  const lines = block.split('\n').filter((l) => l.trim());
  if (!/^WEBVTT(?:[ \t]|$)/.test(lines[0]?.trim() || '')) return [block];
  const timed = (i) => isTimingLine((lines[i] || '').trim());
  if (timed(1)) return [block];
  for (let i = 1; i < lines.length; i += 1) {
    if (timed(i) || timed(i + 1)) return [lines.slice(0, i).join('\n'), lines.slice(i).join('\n')];
  }
  return [block];
}

function captionBlocks(text, webvtt) {
  const blocks = text.split(/\n\s*\n/);
  if (!webvtt) return blocks;
  if (blocks.length) blocks.splice(0, 1, ...splitHeaderCue(blocks[0]));
  return blocks.filter((b) => {
    const lines = b
      .split('\n')
      .map((l) => l.trim())
      .filter(Boolean);
    if (!lines.length) return false;
    const first = lines[0];
    const nextIsTiming = lines.length > 1 && isTimingLine(lines[1]);
    // The file header starts with WEBVTT and has no timing line next. A cue
    // identifier may start with the same word when the next line is the timing line.
    if (/^WEBVTT(?:[ \t]|$)/.test(first) && !nextIsTiming) return false;
    if (/^NOTE(?:[ \t]|$)/.test(first)) return false;
    // A cue starts with a timing line or an identifier immediately followed
    // by one. This also permits STYLE and REGION as cue identifiers.
    return isTimingLine(first) || nextIsTiming;
  });
}

/** Strip SRT/WebVTT indices, identifiers, timestamps; one cue's text per line. */
export function parseSrt(content) {
  const normalized = String(content || '').replace(/\r\n?/g, '\n');
  const webvtt = isWebVtt(normalized);
  const out = [];
  // Cues seen so far, and the index the current cue carried (null if none).
  let cues = 0;
  let index = null;
  for (const b of captionBlocks(normalized, webvtt)) {
    const lines = b
      .split('\n')
      .map((l) => l.trim())
      .filter(Boolean);
    let kept = [];
    const cueTexts = [];
    const flushCue = () => {
      const text = spokenCueText(kept.join('\n'), webvtt).replace(/\n+/g, ' ');
      if (text) cueTexts.push(text);
      kept = [];
    };
    let pending = null;
    lines.forEach((l, i) => {
      if (isTimingLine(l)) {
        flushCue();
        cues += 1;
        index = pending;
        pending = null;
        return;
      }
      // WebVTT cue identifiers sit on the first line of a cue, immediately
      // before its timestamp. They are never spoken (backend parse_srt).
      if (webvtt && i === 0 && lines[i + 1] && isTimingLine(lines[i + 1])) return;
      // Digits right before a timestamp are its cue index when they open the
      // block. Inside a compact block they are only if they are the number the
      // sequence expects next; digits right under a timestamp are that cue's
      // dialogue ("3", "1984"), since a cue needs text.
      if (/^\d+$/.test(l) && lines[i + 1] && isTimingLine(lines[i + 1])) {
        const expected = (index ?? cues) + 1;
        if (i === 0 || (index !== null && !isTimingLine(lines[i - 1]) && Number(l) === expected)) {
          pending = Number(l);
          return;
        }
      }
      kept.push(l);
    });
    flushCue();
    const text = cueTexts.join(' ');
    if (text) out.push(text);
  }
  return out.join('\n');
}

/** Convert an imported file's raw content → plain text, by extension. */
export function importToText(filename, content) {
  const ext = String(filename || '')
    .toLowerCase()
    .split('.')
    .pop();
  if (ext === 'srt' || ext === 'vtt') return parseSrt(content);
  // .txt and anything else: use as-is.
  return String(content || '');
}
