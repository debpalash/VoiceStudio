import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { DubSourceFacts } from './dub-source-facts';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(cleanup);

const values = () => screen.getAllByRole('definition').map((value) => value.textContent);

it('lists the source settings as label and value rows, without the dub language', () => {
  render(<DubSourceFacts spoken="Auto" subtitles="English" keepsBackground />);
  const terms = screen.getAllByRole('term').map((term) => term.textContent);
  expect(terms).toEqual(['dub.source_language', 'dub.flow_srt_language', 'dub.keep_background']);
  expect(values()).toEqual(['Auto', 'English', 'common.yes']);
  expect(screen.queryByText('dub.target_language')).toBeNull();
});

it('says when the background is not kept', () => {
  render(<DubSourceFacts spoken="French" subtitles="French" keepsBackground={false} />);
  expect(values()).toEqual(['French', 'French', 'common.no']);
});
