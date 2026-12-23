import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { expect, it, vi } from 'vitest';
import type { DubSession } from './dub-session';

const mock = vi.hoisted(() => ({ api: vi.fn(), resume: vi.fn() }));
vi.mock('@/lib/api/client', () => ({ apiJson: mock.api, describeError: String }));
vi.mock('@/hooks/use-engines', () => ({ useEngines: () => ({}), engineFamilyState: () => null }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@tanstack/react-router', () => ({ Link: () => <a>choose</a> }));
vi.mock('@/components/agent-fix-button', () => ({ AgentFixButton: () => null }));
vi.mock('./dub-session', () => ({
  cancelDub: vi.fn(),
  discardDubRecovery: vi.fn(),
  resumeDub: mock.resume,
}));
import { DubRecoveryBanner } from './dub-recovery-banner';

it('turns speech to text on and resumes a dub that stopped because it was off', async () => {
  mock.api.mockResolvedValue({ enabled: true });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DubRecoveryBanner
        input={{ current: null }}
        installedAsrModel={undefined}
        recoverWithInstalledAsr={vi.fn()}
        recoveringAsr={false}
        session={
          {
            jobId: 'job-1',
            asrModelMissing: { error: 'asr_disabled' },
            recovery: 'transcribing',
          } as DubSession
        }
      />
    </QueryClientProvider>,
  );
  expect(screen.getByText('asr_missing.off')).toBeInTheDocument();
  expect(screen.queryByText('choose')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'modelSettings.asr_enabled' }));
  // Names its video, so a video opened meanwhile is not resumed instead.
  await waitFor(() => expect(mock.resume).toHaveBeenCalledWith('job-1'));
  expect(mock.api).toHaveBeenCalledWith(
    '/engines/asr/enabled',
    expect.objectContaining({ body: JSON.stringify({ enabled: true }) }),
  );
});
