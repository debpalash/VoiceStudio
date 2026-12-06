import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DubUrlForm, dubLinkDraft } from './dub-url-form';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

afterEach(() => {
  cleanup();
  dubLinkDraft.setState(() => ({ key: null, url: '', cookieError: false, fetchSubs: false }));
});

const form = (draftKey: string) =>
  render(<DubUrlForm draftKey={draftKey} disabled={false} onSubmit={vi.fn()} />);

it('keeps a half-typed link and its cookie file when the layout remounts the form', () => {
  const first = form('new:job');
  fireEvent.change(screen.getByLabelText('dub.paste_url'), {
    target: { value: 'https://example.com/watch?v=1' },
  });
  const cookies = new File(['# Netscape HTTP Cookie File'], 'cookies.txt', { type: 'text/plain' });
  fireEvent.change(screen.getByLabelText('dub.youtube_cookie_file'), {
    target: { files: [cookies] },
  });
  // Crossing the dock width swaps the whole Dubbing layout, unmounting the form.
  first.unmount();
  form('new:job');
  expect(screen.getByLabelText('dub.paste_url')).toHaveValue('https://example.com/watch?v=1');
  expect(screen.getByText('cookies.txt')).toBeTruthy();
});

it('starts empty for another project or source', () => {
  form('new:job').unmount();
  dubLinkDraft.setState((state) => ({ ...state, key: 'new:job', url: 'https://example.com/a' }));
  form('replace:other:');
  expect(screen.getByLabelText('dub.paste_url')).toHaveValue('');
});
