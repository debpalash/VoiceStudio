import { cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DubUrlForm, dubLinkDraft, dubLinkMode, useDubLinkProject } from './dub-url-form';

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

it('drops a link abandoned in one project once another project opens', () => {
  const project = renderHook(({ id }) => useDubLinkProject(id), { initialProps: { id: '' } });
  dubLinkDraft.setState((state) => ({ ...state, key: 'new:', url: 'https://example.com/a' }));
  dubLinkMode.setState(() => 'job:');
  // A layout remount is the same project: the draft stays.
  project.unmount();
  const again = renderHook(({ id }) => useDubLinkProject(id), { initialProps: { id: '' } });
  expect(dubLinkDraft.state.url).toBe('https://example.com/a');
  // Importing a file instead opens a project; removing it goes back to blank.
  again.rerender({ id: 'job' });
  again.rerender({ id: '' });
  form('new:');
  expect(screen.getByLabelText('dub.paste_url')).toHaveValue('');
  expect(dubLinkMode.state).toBeNull();
});
