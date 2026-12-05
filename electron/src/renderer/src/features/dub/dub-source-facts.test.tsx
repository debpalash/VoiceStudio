import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { DubSourceFacts } from './dub-source-facts';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(cleanup);

it('lists the source settings without repeating the dub language', () => {
  render(<DubSourceFacts spoken="Auto" subtitles="English" keepsBackground />);
  const terms = screen.getAllByRole('term').map((term) => term.textContent);
  expect(terms).toEqual(['dub.source_language', 'dub.flow_srt_language']);
  expect(screen.getAllByRole('definition').map((value) => value.textContent)).toEqual([
    'Auto',
    'English',
  ]);
  expect(screen.queryByText('dub.target_language')).toBeNull();
  expect(screen.getByText('dub.flow_background_yes')).toBeTruthy();
});

it('says when the background is not kept', () => {
  render(<DubSourceFacts spoken="French" subtitles="French" keepsBackground={false} />);
  expect(screen.getByText('dub.flow_background_no')).toBeTruthy();
});
