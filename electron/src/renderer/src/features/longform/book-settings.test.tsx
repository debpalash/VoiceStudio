import { render } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

vi.mock('@/components/pipeline-failure', () => ({ PipelineFailure: () => null }));

import { BookSettings } from './book-settings';
import { blankLongformDraft } from './longform-session';

// The setup pane draws its direct child sections as one flat list; a wrapper
// element here would leave cover, loudness and pronunciation as boxed cards.
it('renders its sections as direct children of the setup pane', () => {
  const { container } = render(
    <BookSettings
      draft={blankLongformDraft()}
      disabled={false}
      pronunciation
      onChange={vi.fn()}
      onBusy={vi.fn()}
    />,
  );
  const children = Array.from(container.children);
  expect(children.length).toBeGreaterThan(1);
  for (const child of children) expect(child.getAttribute('data-slot')).toBe('settings-section');
});
