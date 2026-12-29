/**
 * scrub — redact credential-shaped substrings and home directories.
 *
 * The frontend twin of backend/core/scrub.py; must stay at least as strict for
 * the shapes a webview can see (home paths + credential-shaped substrings; env
 * vars aren't reachable from JS).
 *
 * Extracted from utils/bugReport.js (#1177) so transport-layer code can scrub
 * without importing the report builder: bugReport.js statically imports
 * api/client.ts, so client.ts importing bugReport.js back would be a module
 * cycle. This module imports nothing — anyone can depend on it. bugReport.js
 * re-exports `scrubText`/`REDACTED` so every existing import keeps working.
 */

export const REDACTED = '***REDACTED***';

// Thresholds mirror backend/core/scrub.py: long enough that identifiers
// like `hf_hub` or `sk-learn` survive, short enough that real tokens don't.
const TOKEN_PATTERNS = [
  /hf_[A-Za-z0-9]{30,}/g, // HuggingFace
  /github_pat_[A-Za-z0-9_]{20,}/g, // GitHub fine-grained PAT
  /gh[pousr]_[A-Za-z0-9]{30,}/g, // GitHub classic tokens
  /sk-[A-Za-z0-9_-]{20,}/g, // OpenAI-style API keys
  // A backend error can carry a secret from any provider over HTTP into
  // error.message/.stack — the webview has no env-var backstop, so these
  // shapes are its only defense. Mirror backend/core/scrub.py.
  /eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,}/g, // JWT (Bearer)
  /AIza[0-9A-Za-z_-]{35}/g, // Google API key
  /xox[baprs]-[A-Za-z0-9-]{10,}/g, // Slack token
  /AKIA[0-9A-Z]{16}/g, // AWS access key id
  /bearer\s+[A-Za-z0-9._-]{16,}/gi, // opaque bearer tokens
];

// Secrets in a URL query string — redact the value, keep the param name.
const URL_SECRET_NAMES = new Set([
  'access_token',
  'access-token',
  'accesstoken',
  'api_key',
  'api-key',
  'apikey',
  'auth_token',
  'auth-token',
  'authtoken',
  'token',
  'secret',
  'password',
  'passwd',
  'pwd',
  'pin',
]);
const URL_SECRET_NAME = `(?:${[...URL_SECRET_NAMES].join('|')})`;
const URL_SECRET_RE = new RegExp(`(?<![\\w%+.-])(${URL_SECRET_NAME}=)([^&\\s"'#]{6,})`, 'gi');
// Each known ASCII name needs at most three source characters per encoded
// byte. Name probes have this fixed bound, and matched values are scanned once.
const MAX_QUERY_NAME_CHARS = 3 * Math.max(...[...URL_SECRET_NAMES].map((name) => name.length));

function rawQuoteEnd(text, start, limit = text.length) {
  const quote = text[start];
  let end = start + 1;
  while (end < limit) {
    const char = text[end++];
    if (char === '\\' && end < limit) end++;
    else if (char === quote) break;
  }
  return end;
}

function quotedUrlEnd(text, position, cache) {
  // Validate each structured line once; its real JSON-string end is stronger
  // evidence than bracket/comma punctuation inside an opaque credential.
  if (position >= (cache.lineEnd ?? -1)) {
    cache.lineStart = text.lastIndexOf('\n', position - 1) + 1;
    const end = text.indexOf('\n', position);
    cache.lineEnd = end < 0 ? text.length : end;
    try {
      JSON.parse(text.slice(cache.lineStart, cache.lineEnd));
      cache.json = true;
    } catch {
      cache.json = false;
    }
  }
  let slashStart = position;
  while (slashStart > cache.lineStart && text[slashStart - 1] === '\\') slashStart--;
  if (text[position] === '"' && cache.json && (position - slashStart) % 2 === 0)
    return rawQuoteEnd(text, position, cache.lineEnd) - 1;

  // Other literals must end their whole URI token. Cache one forward scan
  // per token, so failed candidates never rescan the remaining suffix.
  if (position >= (cache.tokenEnd ?? -1)) {
    let end = position + 1;
    const quotes = { "'": -1, '"': -1 };
    let lastQuery = -1;
    while (end < text.length && !/\s/.test(text[end])) {
      if (text[end] === '"' || text[end] === "'") quotes[text[end]] = end;
      if (text[end] === '?' || text[end] === '&') lastQuery = end;
      end++;
    }
    const bounds = {};
    for (const [quote, candidate] of Object.entries(quotes)) {
      if (candidate < 0 || candidate < lastQuery) {
        bounds[quote] = null;
        continue;
      }
      let tail = candidate + 1;
      while (tail < end && '}]'.includes(text[tail])) tail++;
      if (tail < end && text[tail] === ',') tail++;
      bounds[quote] = tail === end ? candidate : null;
    }
    cache.tokenEnd = end;
    cache.bounds = bounds;
  }
  const bound = cache.bounds[text[position]];
  return bound !== null && bound > position ? bound : null;
}

function scrubUrlQueries(text) {
  const parts = [];
  let copied = 0;
  let position = 0;
  let urlEnd = null;
  const quoteCache = {};
  while (position < text.length) {
    const char = text[position];
    if (urlEnd !== null && position >= urlEnd) urlEnd = null;
    if (
      urlEnd === null &&
      (char === '"' || char === "'") &&
      (text.startsWith('http://', position + 1) || text.startsWith('https://', position + 1))
    ) {
      urlEnd = quotedUrlEnd(text, position, quoteCache);
    }
    if (text[position] !== '?' && text[position] !== '&') {
      position++;
      continue;
    }
    const nameStart = position + 1;
    let nameEnd = nameStart;
    const limit = Math.min(text.length, nameStart + MAX_QUERY_NAME_CHARS);
    while (nameEnd < limit && !'=?&#"\''.includes(text[nameEnd]) && !/\s/.test(text[nameEnd]))
      nameEnd++;
    let known = false;
    if (text[nameEnd] === '=') {
      try {
        known = URL_SECRET_NAMES.has(
          decodeURIComponent(text.slice(nameStart, nameEnd).replace(/\+/g, ' ')).toLowerCase(),
        );
      } catch {
        // A malformed encoded name cannot be an accepted credential parameter.
      }
    }
    if (!known) {
      position++;
      continue;
    }
    const valueStart = nameEnd + 1;
    const valueLimit = urlEnd ?? text.length;
    let end = valueStart;
    let quoteStart = end;
    while (quoteStart < valueLimit && text[quoteStart] === '\\') quoteStart++;
    if (
      quoteStart > end &&
      quoteStart < valueLimit &&
      (text[quoteStart] === '"' || text[quoteStart] === "'")
    ) {
      // Match the enclosing JSON/log quote depth. More deeply escaped
      // quotes belong to the credential, rather than ending its value.
      const escapeDepth = quoteStart - end;
      const quote = text[quoteStart];
      end = quoteStart + 1;
      while (end < valueLimit) {
        const slashStart = end;
        while (end < valueLimit && text[end] === '\\') end++;
        const closes = end - slashStart === escapeDepth && end < valueLimit && text[end] === quote;
        if (end < valueLimit) end++;
        if (closes) break;
      }
    } else if (end < valueLimit && (text[end] === '"' || text[end] === "'")) {
      end = rawQuoteEnd(text, end, valueLimit);
    }
    // Quoted fragments may be adjacent parts of the same HTTP credential.
    while (end < valueLimit && !'&#'.includes(text[end]) && !/\s/.test(text[end])) {
      if (text[end] === '"' || text[end] === "'") {
        const after = end + 1;
        // Preserve terminal log quotes; otherwise consume the entire
        // fragment, failing closed if its closing quote is missing.
        if (after === text.length || /\s/.test(text[after]) || '&#'.includes(text[after])) break;
        end = rawQuoteEnd(text, end, valueLimit);
      } else end++;
    }
    parts.push(text.slice(copied, valueStart), REDACTED);
    copied = position = end;
  }
  parts.push(text.slice(copied));
  return parts.join('');
}

// The credential of a mirror or proxy address, `https://user:token@host`, up to
// the last `@` before the host (as in backend/core/scrub.py). Other schemes hold
// no secret there (`ssh://git@host`).
const URL_USERINFO_RE = /(https?:\/\/)[^\s/?#"\\]+@/gi;

// A home folder name, as in backend/core/scrub.py; both are tested against
// tests/fixtures/home_paths.json. It can hold spaces ("Jane Doe"), but only when
// a separator or closing quote follows, so "/home/bob and more" still loses just
// "bob", and an apostrophe followed by more name ("O'Brien"), not the closing
// quote of a list item.
const HOME_WORD = `[^\\\\/\\s"':]+(?:'(?![,;)\\]}>])[^\\\\/\\s"':]+)*`;
const HOME_NAME = `(?:${HOME_WORD}(?:[ \\t\\u00a0\\u2007\\u202f]${HOME_WORD})*(?=[\\\\/"'])|${HOME_WORD})`;
const HOME_PATTERNS = [
  // Windows, before the shapes below or `C:/Users/<name>` would leave `C:~`.
  // Python and JSON print each backslash doubled, and quoting that doubles it again.
  `(?:file:///)?[A-Za-z]:(?:\\\\+|/)Users(?:\\\\+|/)${HOME_NAME}`,
  `/Users/${HOME_NAME}`, // macOS
  `/home/${HOME_NAME}`, // Linux
  `\\\\(?:Users|home)\\\\+${HOME_NAME}`, // `\\server\Users\<name>`, `\\wsl$\Ubuntu\home\<name>`
].map((pattern) => new RegExp(pattern, 'gi'));

const escapeRegExp = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/**
 * The running user's real home directory, where this context can see it (the
 * main process; the sandboxed renderer has no `process`). It is removed first
 * and whole, whatever characters its folder name holds, in both slash styles.
 */
function realHomePatterns() {
  const env = globalThis.process?.env;
  if (!env) return [];
  const homes = [env.HOME, env.USERPROFILE].filter(
    (home) => typeof home === 'string' && home.replace(/[\\/]+$/, '').length > 3,
  );
  return homes.flatMap((home) => {
    const trimmed = home.replace(/[\\/]+$/, '');
    const forms = new Set([trimmed, trimmed.replace(/\\/g, '/')]);
    return [...forms].map((form) => {
      const pattern = escapeRegExp(form).replace(/(?:\\\\)+/g, '\\\\+');
      // As in scrub.py: the name must end here. Punctuation ends it only when the text
      // stops there too, so `/home/jane+doe` is left whole for the patterns above.
      return new RegExp(`${pattern}(?=:|[,;.)\\]}>!?]*(?:$|[\\\\/\\s"':]))`, 'gi');
    });
  });
}

/** Redact credential-shaped substrings and home directories. */
export function scrubText(text) {
  if (text == null) return '';
  let s = String(text);
  for (const pat of TOKEN_PATTERNS) s = s.replace(pat, REDACTED);
  // Before the queries: `user:pw&token=x@host` is one credential.
  s = s.replace(URL_USERINFO_RE, `$1${REDACTED}@`);
  // Preserve escaped quote delimiters before the free-text fallback runs.
  s = scrubUrlQueries(s);
  s = s.replace(URL_SECRET_RE, (_m, name) => `${name}${REDACTED}`);
  for (const pat of [...realHomePatterns(), ...HOME_PATTERNS]) s = s.replace(pat, '~');
  return s;
}
