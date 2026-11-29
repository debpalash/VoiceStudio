import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { launchSmokeBrowser, openMockedPage } from './smoke-api-mock.mjs';

function ffmpeg(...args) {
  return execFileSync('ffmpeg', ['-nostdin', '-loglevel', 'error', ...args], { maxBuffer: 8 * 1024 * 1024 });
}

const browser = await launchSmokeBrowser();
const dir = await mkdtemp(join(tmpdir(), 'voicestudio-clone-mp3-'));
try {
  const url = (process.env.VOICESTUDIO_UI_URL || 'http://localhost:3912') + '/#/clone';
  for (const { rate, copy } of [
    { rate: 16000, copy: false }, // Exactly 75 seconds of input samples.
    { rate: 16000, copy: true },
    { rate: 44100, copy: true },
  ]) {
    const name = `${copy ? 'cut' : 'exact'}-${rate}.mp3`;
    const clip = join(dir, name);
    if (copy) {
      const source = join(dir, `source-${rate}.mp3`);
      ffmpeg('-f', 'lavfi', '-i', `sine=sample_rate=${rate}:duration=91`, '-c:a', 'libmp3lame', source);
      ffmpeg('-ss', '15', '-t', '75', '-i', source, '-c', 'copy', clip);
    } else {
      ffmpeg('-f', 'lavfi', '-i', `sine=sample_rate=${rate}:duration=75`, '-c:a', 'libmp3lame', clip);
    }
    // FFmpeg versions keep different amounts of audio at a stream-copy boundary.
    // Count decoded mono samples independently of the renderer's MP3 duration probe.
    const pcm = ffmpeg('-i', clip, '-ac', '1', '-f', 's16le', 'pipe:1');
    const duration = pcm.length / (2 * rate);
    if (!copy) assert.equal(duration, 75);

    const page = await openMockedPage(browser, { fixtures: { '/api/profiles': [] } });
    await page.goto(url);
    const input = page.locator('input[type=file][accept^="audio/"]').first();
    await input.setInputFiles({ name, mimeType: 'audio/mpeg', buffer: await readFile(clip) });
    if (duration > 75) {
      const error = page.getByText(/^The clip is [\d.]+s\. The engine accepts at most 75s/);
      await error.waitFor();
      const reported = Number((await error.textContent()).match(/is ([\d.]+)s/)[1]);
      assert.ok(Math.abs(reported - duration) <= 1 / 48000, `${name}: ${reported} vs ${duration}`);
    } else {
      await page.getByText(name, { exact: true }).first().waitFor();
    }
    await page.close();
  }
  console.log('Clone distinguishes MP3 frame padding from genuinely over-limit audio.');
} finally {
  await browser.close();
  await rm(dir, { recursive: true, force: true });
}
