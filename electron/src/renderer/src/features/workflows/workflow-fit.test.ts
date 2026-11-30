import { expect, it } from 'vitest';
import { openingViewport } from './workflow-fit';

it('fits a wide workflow into view without zooming past natural size', () => {
  const view = openingViewport({ x: 40, y: 80, width: 2400, height: 300 }, 1000, 700);
  expect(view.zoom).toBeLessThan(1);
  // Every step fits beside the floating palette.
  expect(view.x + 40 * view.zoom).toBeGreaterThanOrEqual(64);
  expect(view.x + (40 + 2400) * view.zoom).toBeLessThanOrEqual(1000);
});

it('keeps both ends of a workflow visible beside the palette on a 500px canvas', () => {
  const bounds = { x: -80, y: 0, width: 2270, height: 300 };
  const view = openingViewport(bounds, 500, 400);
  const left = view.x + bounds.x * view.zoom;
  expect(left).toBeGreaterThanOrEqual(64);
  expect(left + bounds.width * view.zoom).toBeLessThanOrEqual(500);
});

it('starts a short workflow near the top instead of the vertical middle', () => {
  const view = openingViewport({ x: 40, y: 80, width: 600, height: 150 }, 1100, 1400);
  expect(view.zoom).toBe(1);
  expect(view.y + 80 * view.zoom).toBe(40);
});

it('keeps both ends of a wide workflow visible on a compact canvas', () => {
  const view = openingViewport({ x: 0, y: 0, width: 50000, height: 200 }, 500, 700);
  expect(view.x).toBeGreaterThanOrEqual(64);
  expect(view.x + 50000 * view.zoom).toBeLessThanOrEqual(500);
});

it('keeps a tall workflow fully in view', () => {
  const view = openingViewport({ x: 0, y: 0, width: 400, height: 3000 }, 1000, 700);
  expect(view.y).toBeGreaterThanOrEqual(0);
  expect(view.y + 3000 * view.zoom).toBeLessThanOrEqual(700);
});
