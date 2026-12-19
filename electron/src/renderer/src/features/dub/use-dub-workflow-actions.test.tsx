import { argosInstall } from '@/lib/install-activity';
import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  batch: vi.fn(),
  install: vi.fn(),
  success: vi.fn(),
  error: vi.fn(),
}));
vi.mock('sonner', () => ({ toast: { success: mocks.success, error: mocks.error } }));
vi.mock('./argos-packs', () => ({ argosPackInstall: mocks.install }));
vi.mock('./dub-session', () => ({
  translateDubWithAgent: vi.fn(),
  translateDubBatchWithAgent: mocks.batch,
  setDubQuality: vi.fn(),
  translateDub: vi.fn(),
  translateDubBatch: vi.fn(),
  generateDub: vi.fn(),
  generateDubBatch: vi.fn(),
}));
import { unfoldTo, useDubWorkflowActions } from './use-dub-workflow-actions';

const t = (key: string) => key;
const input = () =>
  ({
    session: { quality: 'agent' },
    selectedTranslationAgent: { id: 'codex', label: 'Codex' },
    code: 'es',
    batchTargets: [
      { lang: 'Spanish', code: 'es' },
      { lang: 'French', code: 'fr' },
    ],
    target: 'es',
    t,
    missingArgosPacks: [{ source_lang: 'en', target_lang: 'es', installed: false }],
    argosPackRequest: { target_langs: ['es'] },
    queryClient: { invalidateQueries: vi.fn() },
    guide: {},
    guideDestination: null,
  }) as never;

beforeEach(() => vi.clearAllMocks());

it('does not announce completion when the agent batch was cancelled', async () => {
  mocks.batch.mockImplementation(async (_t, _a, outcome) => {
    outcome.completed = false;
    return [];
  });
  const { result } = renderHook(() => useDubWorkflowActions(input()));
  await act(() => result.current.translateTargets());
  expect(mocks.success).not.toHaveBeenCalled();
  expect(mocks.error).not.toHaveBeenCalled();
});

it('announces completion for a finished agent batch', async () => {
  mocks.batch.mockImplementation(async (_t, _a, outcome) => {
    outcome.completed = true;
    return [];
  });
  const { result } = renderHook(() => useDubWorkflowActions(input()));
  await act(() => result.current.translateTargets());
  expect(mocks.success).toHaveBeenCalledWith('dub.agent_translation_complete');
});

it('shows a localized message, not raw exception text, when a pack install fails', async () => {
  mocks.install.mockRejectedValue(new Error('EACCES: /Users/x/.argos'));
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  const { result } = renderHook(() => useDubWorkflowActions(input()));
  await act(() => result.current.installArgosLanguagePacks());
  expect(mocks.error).toHaveBeenCalledWith('dub.argos_install_failed');
  expect(argosInstall.state).toBe('');
});

it('unfolds every Advanced group around a guide target', () => {
  document.body.innerHTML =
    '<details id="outer"><details id="inner"><button id="target"></button></details></details>';
  unfoldTo(document.getElementById('target'));
  expect((document.getElementById('outer') as HTMLDetailsElement).open).toBe(true);
  expect((document.getElementById('inner') as HTMLDetailsElement).open).toBe(true);
  unfoldTo(null);
  document.body.innerHTML = '';
});

it('keeps the Argos notification across navigation and prevents duplicate installs', async () => {
  let finish!: () => void;
  mocks.install.mockReturnValueOnce(
    new Promise<void>((resolve) => {
      finish = resolve;
    }),
  );
  const first = renderHook(() => useDubWorkflowActions(input()));
  const pending = first.result.current.installArgosLanguagePacks();
  first.unmount();
  expect(argosInstall.state).toBe('en → es');
  const next = renderHook(() => useDubWorkflowActions(input()));
  await next.result.current.installArgosLanguagePacks();
  expect(mocks.install).toHaveBeenCalledTimes(1);
  finish();
  await pending;
  expect(argosInstall.state).toBe('');
});
