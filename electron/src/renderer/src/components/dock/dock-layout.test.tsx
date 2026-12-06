import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { panel, split } from './dock-tree';
import { DockLayout, minimum, type DockPanelSpec } from './dock-layout';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

afterEach(() => {
  cleanup();
  document.documentElement.dir = '';
});

const specs = new Map<string, DockPanelSpec>(
  [
    ['setup', 240],
    ['preview', 200],
    ['transcript', 440],
  ].map(([id, min]): [string, DockPanelSpec] => [
    id as string,
    { id: id as string, title: id as string, min: min as number, content: null, visible: true },
  ]),
);

it('adds up side-by-side minimums along an axis and takes the largest across it', () => {
  const pair = split('row', [panel('preview'), panel('transcript')], [0.5, 0.5]);
  // Side by side, both panels need their width plus the divider between them.
  expect(minimum(pair, specs, 'row')).toBe(200 + 440 + 6);
  // Measured across the row, the taller of the two decides.
  expect(minimum(pair, specs, 'column')).toBe(440);
  const stacked = split('column', [panel('setup'), pair], [0.5, 0.5]);
  expect(minimum(stacked, specs, 'row')).toBe(646);
});

it('keeps the dock left to right in a right-to-left language, with panels reading RTL', () => {
  document.documentElement.dir = 'rtl';
  const { container } = render(
    <DockLayout
      layout={split('row', [panel('preview'), panel('transcript')], [0.5, 0.5])}
      onLayout={vi.fn()}
      panels={[...specs.values()]}
    />,
  );
  expect(container.querySelector('[data-slot="dock-layout"]')).toHaveAttribute('dir', 'ltr');
  expect(container.querySelector('[data-dock-slot="preview"]')).toHaveAttribute('dir', 'rtl');
});
