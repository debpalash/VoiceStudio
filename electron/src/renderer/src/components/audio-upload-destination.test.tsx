import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { AudioUploadDestination } from './audio-upload-destination';

const status = vi.hoisted(() => ({ remote: false, baseUrl: 'https://desktop.example:8443/api' }));
vi.mock('@/hooks/use-backend-status', () => ({ useBackendStatus: () => status }));
vi.mock('@/lib/api/client', () => ({
  absoluteApiBase: () => 'https://audio.example:8444/voice/api?key=private',
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

it('discloses only the receiving API host and port, including a separate web API', () => {
  const { rerender } = render(<AudioUploadDestination />);
  expect(screen.getByText(/audio\.example:8444/)).toHaveTextContent(
    'clone.upload_audio → audio.example:8444',
  );
  expect(document.body.textContent).not.toContain('private');
  status.remote = true;
  rerender(<AudioUploadDestination />);
  expect(screen.getByText(/desktop\.example:8443/)).toBeInTheDocument();
});
