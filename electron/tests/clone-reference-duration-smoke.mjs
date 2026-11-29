import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { launchSmokeBrowser, openMockedPage } from './smoke-api-mock.mjs';

function ffmpeg(...args) {
  execFileSync('ffmpeg', ['-nostdin', '-loglevel', 'error', ...args]);
}

const browser = await launchSmokeBrowser();
const dir = await mkdtemp(join(tmpdir(), 'voicestudio-clone-mp3-'));
try {
  const page = await openMockedPage(browser, { fixtures: { '/api/profiles': [] } });
  await page.goto((process.env.VOICESTUDIO_UI_URL || 'http://localhost:3912') + '/#/clone');
  const input = page.locator('input[type=file][accept^="audio/"]').first();

  // The same stream-copy command produces two nominally 75-second MP3s.
  // Only the 44.1 kHz cut has more than 75 seconds of decoded audio.
  for (const rate of [44100, 16000]) {
    const source = join(dir, `source-${rate}.mp3`);
    const name = `cut-${rate}.mp3`;
    const clip = join(dir, name);
    ffmpeg('-f', 'lavfi', '-i', `sine=sample_rate=${rate}:duration=91`, '-c:a', 'libmp3lame', source);
    ffmpeg('-ss', '15', '-t', '75', '-i', source, '-c', 'copy', clip);
    await input.setInputFiles({ name, mimeType: 'audio/mpeg', buffer: await readFile(clip) });

    if (rate === 44100) {
      const error = page.getByText(/^The clip is [\d.]+s\. The engine accepts at most 75s/);
      await error.waitFor();
      assert.ok(Number((await error.textContent()).match(/is ([\d.]+)s/)[1]) > 75);
    } else {
      await page.getByText(name, { exact: true }).first().waitFor();
    }
  }
  console.log('Clone distinguishes MP3 frame padding from genuinely over-limit audio.');
} finally {
  await browser.close();
  await rm(dir, { recursive: true, force: true });
}
