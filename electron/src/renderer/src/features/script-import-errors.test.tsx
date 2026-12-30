import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ api: vi.fn(), toast: vi.fn() }));
vi.mock('@/lib/api/client', async (original) => ({
  ...(await original<typeof import('@/lib/api/client')>()),
  apiJson: mocks.api,
}));
vi.mock('sonner', () => ({ toast: { error: mocks.toast } }));
vi.mock('react-i18next', async (original) => ({
  ...(await original<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock('@/hooks/use-engines', () => ({ useEngines: () => ({}) }));
vi.mock('@/hooks/use-profiles', () => ({ useProfiles: () => ({ data: [] }) }));
import { ApiError } from '@/lib/api/client';
import { ScriptPanel } from './clone/script-panel';
import type { WorkflowStep } from './workflows/workflow-model';
import { WorkflowInputs } from './workflows/workflow-inputs';

beforeEach(() => {
  mocks.api.mockReset();
  mocks.toast.mockReset();
});
afterEach(cleanup);

const book = () => new File(['%PDF-1.7'], 'book.pdf', { type: 'application/pdf' });
const offline = () => new ApiError(0, 'The engine is not running');
const proxy = () => new ApiError(524, 'HTTP 524');
const unreadable = () => new ApiError(400, "couldn't parse PDF: English server detail");

it.each([
  [
    'blames the engine, not the script, when it cannot be reached',
    offline,
    'The engine is not running',
  ],
  ['explains a proxy timeout on the engine side', proxy, 'tts_errors.proxy_gateway_error'],
  ['still blames a script that cannot be read', unreadable, 'scriptEdit.import_failed'],
])('Voice Cloning %s', async (_name, error, message) => {
  mocks.api.mockRejectedValue(error());
  render(<ScriptPanel />);
  fireEvent.change(screen.getByLabelText('scriptEdit.import'), { target: { files: [book()] } });
  await waitFor(() => expect(mocks.toast.mock.calls).toEqual([[message]]));
});

it.each([
  [
    'blame the engine, not the script, when it cannot be reached',
    offline,
    'The engine is not running',
  ],
  ['explain a proxy timeout on the engine side', proxy, 'tts_errors.proxy_gateway_error'],
  ['still blame a script that cannot be read', unreadable, 'workflowRun.invalid_scripts'],
])('Workflows %s', async (_name, error, message) => {
  mocks.api.mockRejectedValue(error());
  const step = { id: 'a', kind: 'start', text: '' } as unknown as WorkflowStep;
  render(<WorkflowInputs step={step} onChange={() => {}} />);
  fireEvent.change(screen.getByLabelText('workflowRun.import'), { target: { files: [book()] } });
  expect((await screen.findByRole('alert')).textContent).toBe(message);
});
