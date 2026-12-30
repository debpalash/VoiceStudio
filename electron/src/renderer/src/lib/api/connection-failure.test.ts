import { expect, it } from 'vitest';
import '@/i18n';
import { ApiError, connectionFailureMessage, errorFromResponse } from './client';

const json = (status: number, body: unknown) =>
  errorFromResponse(new Response(JSON.stringify(body), { status }));

it.each([
  [
    'the desktop proxy lost the connection',
    () => json(503, { detail: 'Backend unreachable: ECONNRESET', code: 'backend_connection_lost' }),
    /^Lost the connection to the VoiceStudio backend/,
  ],
  [
    'the desktop proxy cannot reach the engine',
    () => json(503, { detail: 'Backend unreachable: connect failed' }),
    'The local engine is not reachable.',
  ],
  [
    'the engine is still starting',
    () => json(503, { detail: '[starting] VoiceStudio is still starting (models).', step: 'x' }),
    'The local engine is not reachable.',
  ],
  [
    'a proxy answered with its own page',
    () => errorFromResponse(new Response('<html>timeout</html>', { status: 524 })),
    /answered HTTP 524/,
  ],
  [
    'a proxy answered with an empty page',
    () => errorFromResponse(new Response('', { status: 504, statusText: 'Gateway Timeout' })),
    /^A proxy or gateway .* answered HTTP 504/,
  ],
  ['nothing answered', async () => new ApiError(0, 'Unreachable'), 'Unreachable'],
])('says so when %s', async (_name, make, message) => {
  const text = connectionFailureMessage(await make());
  if (typeof message === 'string') expect(text).toBe(message);
  else expect(text).toMatch(message);
});

it.each([
  ['a refused file', () => json(400, { detail: "couldn't parse PDF" })],
  ['a busy engine', () => json(503, { detail: { code: 'sfx_busy', message: 'busy' } })],
  ['a plain error', async () => new Error('Backend unreachable: no')],
])('leaves %s to the screen', async (_name, make) => {
  expect(connectionFailureMessage(await make())).toBeNull();
});
