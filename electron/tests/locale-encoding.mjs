import assert from 'node:assert/strict';
import { readdir, readFile } from 'node:fs/promises';

const directory = new URL('../src/renderer/src/i18n/locales/', import.meta.url);
const rendererDirectory = new URL('../src/renderer/src/', import.meta.url);
const failures = [];
const english = JSON.parse(await readFile(new URL('en.json', directory), 'utf8'));
const placeholders = (text) =>
  [...text.matchAll(/{{\s*([^}]+?)\s*}}/g)].map((match) => match[1]).sort();
const protectedLiterals = [
  'VoiceStudio',
  'Supermetry',
  'Hugging Face',
  'OmniVoice',
  'Faster-Whisper',
  'NLLB',
  'Codex',
  'Claude Code',
  'OpenCode',
  'brew install ffmpeg',
  'sudo apt install ffmpeg',
  'winget install ffmpeg',
  'winget install Gyan.FFmpeg',
  'FFMPEG_PATH',
  'n8n',
  'http://',
  'https://',
  'socks5://',
  'xattr -cr',
  'OMNIVOICE_TORCH_VARIANT=rocm',
  'scripts/build-omnivoice-tts.sh',
  '/v1/audio/transcriptions',
  '--gpus all',
  ':stable-rocm',
  ':stable',
  ':latest',
  '/dev/kfd',
  '/dev/dri',
];
function inspect(value, path, source) {
  if (typeof value === 'string') {
    if (
      /\?{3,}|\uFFFD|Error 500 \(Server Error\)|There was an error\. Please try again later|<span\s+data-ph=|ZXQPH\d+QXZ/.test(
        value,
      )
    ) {
      failures.push(path);
    }
    if (path.endsWith('.repairAgent.placeholder') && /\p{L}\?\p{L}/u.test(value)) {
      failures.push(path);
    }
    if (typeof source === 'string' && !source.includes('?') && value.includes('?')) {
      const trimmed = value.trim();
      const loneSentenceQuestion =
        (trimmed.match(/\?/g) ?? []).length === 1 &&
        trimmed.endsWith('?') &&
        !source.trim().endsWith('…');
      if (!loneSentenceQuestion) failures.push(path);
    }
    if (typeof source === 'string') {
      for (const name of protectedLiterals) {
        if (source.includes(name) && !value.includes(name)) failures.push(path);
      }
      if (path.includes('.settings.terminal_command_') && source.includes('voicestudio')) {
        if (!value.includes('voicestudio')) failures.push(path);
      }
      // Only the English phrases are recognized by the dictation engine.
      if (path.endsWith('.dictation.spoken_punctuation_desc')) {
        for (const [, phrase] of source.matchAll(/“([^”]+)”/g)) {
          if (!value.toLowerCase().includes(phrase)) failures.push(path);
        }
      }
      if (
        path.endsWith('.audiobook.script_placeholder') ||
        path.endsWith('.audiobook.markup_hint')
      ) {
        assert.equal(
          value.match(/^# /gm)?.length ?? 0,
          source.match(/^# /gm)?.length ?? 0,
          `${path}: missing chapter headings`,
        );
      }
      // These are literal commands or code spans that people can copy from the UI.
      // Narrator names in [voice:...] and sample dictionary words can be localized.
      const commands = source.match(
        /<1>.*?<\/1>|\[(?:\/?[a-z-]+|pause [\d.]+s|(?:pause|speed):[\d.]+)\]/g,
      );
      for (const command of commands ?? []) {
        if (!value.includes(command)) failures.push(path);
      }
      // A localized zero plural may say "none" without printing the count.
      const tokens = (text) =>
        placeholders(text).filter((token) => !path.endsWith('_zero') || token !== 'count');
      assert.deepEqual(
        tokens(value),
        tokens(source),
        `${path}: interpolation differs from English`,
      );
    }
    return;
  }
  for (const [key, child] of Object.entries(value)) inspect(child, `${path}.${key}`, source?.[key]);
}
const files = (await readdir(directory)).filter((name) => name.endsWith('.json'));
for (const file of files) {
  const locale = JSON.parse(await readFile(new URL(file, directory), 'utf8'));
  inspect(locale, file, english);
  for (const key of ['uninstall_confirm_title', 'uninstall_confirm_body']) {
    assert.equal(typeof locale.settings?.[key], 'string', `${file}: missing settings.${key}`);
  }
  for (const key of ['profile_name_required', 'saved_profile', 'save_failed']) {
    assert.equal(typeof locale.clone?.[key], 'string', `${file}: missing clone.${key}`);
  }
  for (const namespace of ['backend', 'engines', 'recording', 'nav', 'player', 'tts']) {
    for (const key of Object.keys(english[namespace])) {
      assert.equal(
        typeof locale[namespace]?.[key],
        'string',
        `${file}: missing ${namespace}.${key}`,
      );
    }
  }
}
assert.deepEqual(failures, [], 'Locale strings contain damaged Unicode or provider artifacts');

async function rendererFiles(current) {
  const entries = await readdir(current, { withFileTypes: true });
  const found = [];
  for (const entry of entries) {
    const url = new URL(`${entry.name}${entry.isDirectory() ? '/' : ''}`, current);
    if (entry.isDirectory()) {
      if (url.pathname.includes('/i18n/locales/')) continue;
      found.push(...(await rendererFiles(url)));
    } else if (/\.(?:ts|tsx)$/.test(entry.name)) {
      found.push(url);
    }
  }
  return found;
}

const sourceFailures = [];
const mojibake = /(?:Â[^\p{L}\p{N}]|Ã.|â(?:€|™|œ|€¦|€”|€“)|\uFFFD)/gu;
for (const file of await rendererFiles(rendererDirectory)) {
  const source = await readFile(file, 'utf8');
  for (const match of source.matchAll(mojibake)) {
    const line = source.slice(0, match.index).split('\n').length;
    sourceFailures.push(`${file.pathname.split('/src/renderer/src/')[1]}:${line}`);
  }
}
assert.deepEqual(sourceFailures, [], 'Renderer source contains damaged Unicode');
console.log(`Locale encoding and interpolation: ${files.length} files passed`);
