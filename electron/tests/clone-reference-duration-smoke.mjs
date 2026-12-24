import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { launchSmokeBrowser, openMockedPage } from './smoke-api-mock.mjs';

function ffmpeg(...args) {
  return execFileSync('ffmpeg', ['-nostdin', '-loglevel', 'error', ...args], {
    maxBuffer: 8 * 1024 * 1024,
  });
}

const browser = await launchSmokeBrowser();
const dir = await mkdtemp(join(tmpdir(), 'voicestudio-clone-mp3-'));
try {
  const url = (process.env.VOICESTUDIO_UI_URL || 'http://localhost:3912') + '/#/clone';
  for (const { rate, copy, seconds = 75 } of [
    { rate: 16000, copy: false }, // Exactly 75 seconds of input samples.
    { rate: 16000, copy: true },
    { rate: 44100, copy: true },
    { rate: 44100, copy: false, seconds: 81.28 }, // Well over the limit.
  ]) {
    const name = `${copy ? 'cut' : seconds > 75 ? 'long' : 'exact'}-${rate}.mp3`;
    const clip = join(dir, name);
    if (copy) {
      const source = join(dir, `source-${rate}.mp3`);
      ffmpeg(
        '-f',
        'lavfi',
        '-i',
        `sine=sample_rate=${rate}:duration=91`,
        '-c:a',
        'libmp3lame',
        source,
      );
      ffmpeg('-ss', '15', '-t', '75', '-i', source, '-c', 'copy', clip);
    } else {
      ffmpeg(
        '-f',
        'lavfi',
        '-i',
        `sine=sample_rate=${rate}:duration=${seconds}`,
        '-c:a',
        'libmp3lame',
        clip,
      );
    }
    // FFmpeg versions keep different amounts of audio at a stream-copy boundary.
    // Count decoded mono samples independently of the renderer's MP3 duration probe.
    const pcm = ffmpeg('-i', clip, '-ac', '1', '-f', 's16le', 'pipe:1');
    const duration = pcm.length / (2 * rate);
    if (!copy) assert.equal(duration, seconds);

    const page = await openMockedPage(browser, { fixtures: { '/api/profiles': [] } });
    await page.goto(url);
    const input = page.locator('input[type=file][accept^="audio/"]').first();
    await input.setInputFiles({ name, mimeType: 'audio/mpeg', buffer: await readFile(clip) });
    // Every long clip opens the trimmer; none is refused with a toast.
    const trimmer = page.getByRole('dialog', { name: 'Trim reference audio' });
    const kept = Math.min(duration, 75);
    await trimmer.getByText(`Length: ${kept.toFixed(2)} / 75 s`).waitFor();
    if (process.env.SMOKE_SCREENSHOT_DIR)
      await page.screenshot({ path: join(process.env.SMOKE_SCREENSHOT_DIR, `${name}.png`) });
    assert.equal(await page.getByText(/The engine accepts at most/).count(), 0);
    await trimmer.getByRole('button', { name: 'Use trimmed' }).click();
    await trimmer.waitFor({ state: 'hidden' });
    // Kept whole, a clip within the limit stays the original file; one over it is cut to a WAV.
    const keptName = duration > 75 ? name.replace('.mp3', '.wav') : name;
    await page.getByText(keptName, { exact: true }).first().waitFor();
    await page
      .getByText(`${kept.toFixed(1)}s`, { exact: true })
      .first()
      .waitFor();
    await page.close();
  }
  console.log('Clone opens the trimmer for long clips and cuts only genuinely over-limit audio.');
} finally {
  await browser.close();
  await rm(dir, { recursive: true, force: true });
}
