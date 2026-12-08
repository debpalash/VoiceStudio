import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { panel, split } from './dock-tree';
import { DockLayout, minimum, type DockPanelSpec } from './dock-layout';
import { drawnAt, glide } from './dock-motion';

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
  expect(minimum(pair, specs, 'row')).toBe(200 + 440 + 3);
  // Measured across the row, the taller of the two decides.
  expect(minimum(pair, specs, 'column')).toBe(440);
  const stacked = split('column', [panel('setup'), pair], [0.5, 0.5]);
  expect(minimum(stacked, specs, 'row')).toBe(643);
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

it('starts an interrupted move from where the panel is drawn, not where it was headed', () => {
  // jsdom has no DOMMatrix; this reads translate(e, f) scale(a, d) as the browser does.
  vi.stubGlobal(
    'DOMMatrix',
    class {
      a = 1;
      d = 1;
      e = 0;
      f = 0;
      constructor(value: string) {
        const [a, , , d, e, f] = value.match(/-?[\d.]+/g)!.map(Number);
        Object.assign(this, { a, d, e, f });
      }
    },
  );
  const node = document.createElement('div');
  node.style.transform = 'matrix(0.5, 0, 0, 2, 30, -10)';
  const cancel = vi.fn();
  node.getAnimations = () => [{ cancel } as unknown as Animation];
  const slot = new DOMRect(100, 50, 200, 80);
  const drawn = drawnAt(node, slot)!;
  expect([drawn.left, drawn.top, drawn.width, drawn.height]).toEqual([130, 40, 100, 160]);
  // The old move stops, so the new one replaces it from that place.
  expect(cancel).toHaveBeenCalledOnce();
  // A panel at rest is drawn exactly in its slot.
  node.getAnimations = () => [];
  expect(drawnAt(node, slot)).toBe(slot);
  vi.unstubAllGlobals();
});

it('lets only the latest move restore the slot when a move is interrupted', () => {
  const slot = document.createElement('div');
  const node = document.createElement('div');
  const runs: { on: Record<string, () => void> }[] = [];
  node.animate = (() => {
    const run = { on: {} as Record<string, () => void>, cancel: vi.fn() };
    runs.push(run);
    return {
      ...run,
      addEventListener: (type: string, listener: () => void) => (run.on[type] = listener),
    };
  }) as unknown as HTMLElement['animate'];
  node.getAnimations = () => [];
  const at = (left: number) => new DOMRect(left, 0, 100, 100);
  glide(slot, node, at(0), at(200));
  glide(slot, node, at(200), at(400));
  // The first move's cancel arrives after the second started: the slot stays open.
  runs[0].on.cancel();
  expect(slot.style.overflow).toBe('visible');
  runs[1].on.finish();
  expect(slot.style.overflow).toBe('');
});
