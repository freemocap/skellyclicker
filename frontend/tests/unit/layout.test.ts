import {describe, expect, it} from 'vitest';
import {fitGrid, layoutViews, nextLayout, type Rect} from '../../src/features/labeling/layout';

describe('fitGrid', () => {
  it('puts 3 wide views side by side in a wide window', () => {
    const fit = fitGrid(3, 1800, 600, 4 / 3);
    expect([fit.cols, fit.rows]).toEqual([3, 1]);
    expect(fit.imageWidth).toBeCloseTo(600);
    expect(fit.imageHeight).toBeCloseTo(450);
  });

  it('stacks them in a tall window', () => {
    expect(fitGrid(3, 600, 1800, 4 / 3).cols).toBe(1);
  });

  it('uses 2×2 for 4 views in a square-ish window', () => {
    const fit = fitGrid(4, 1200, 900, 4 / 3);
    expect([fit.cols, fit.rows]).toEqual([2, 2]);
  });

  it('never overflows, counting captions and gaps', () => {
    for (const n of [1, 2, 3, 5, 8]) {
      const fit = fitGrid(n, 1000, 700, 16 / 9, 18, 6);
      expect(fit.cols * fit.imageWidth + (fit.cols - 1) * 6).toBeLessThanOrEqual(1000 + 1e-9);
      expect(fit.rows * (fit.imageHeight + 18) + (fit.rows - 1) * 6).toBeLessThanOrEqual(700 + 1e-9);
    }
  });

  it('handles empty input', () => {
    expect(fitGrid(0, 100, 100, 1).imageWidth).toBe(0);
    expect(fitGrid(2, 0, 100, 1).imageWidth).toBe(0);
  });
});

const input = (n: number, width: number, height: number, active = 0) => ({
  width,
  height,
  aspects: Array.from({length: n}, () => 4 / 3),
  active,
  captionHeight: 18,
  gap: 6,
});

function inside(r: Rect, width: number, height: number) {
  expect(r.x).toBeGreaterThanOrEqual(-1e-9);
  expect(r.y).toBeGreaterThanOrEqual(-1e-9);
  expect(r.x + r.width).toBeLessThanOrEqual(width + 1e-9);
  expect(r.y + r.height).toBeLessThanOrEqual(height + 1e-9);
}

function overlaps(a: Rect, b: Rect) {
  return a.x < b.x + b.width - 1e-9 && b.x < a.x + a.width - 1e-9 && a.y < b.y + b.height - 1e-9 && b.y < a.y + a.height - 1e-9;
}

describe('layoutViews', () => {
  it('grid: every view, same size, inside and not overlapping', () => {
    const rects = layoutViews('grid', input(3, 1800, 600)) as Rect[];
    expect(rects.every(Boolean)).toBe(true);
    expect(new Set(rects.map((r) => r.width.toFixed(6))).size).toBe(1);
    rects.forEach((r) => inside(r, 1800, 600));
    expect(overlaps(rects[0]!, rects[1]!) || overlaps(rects[1]!, rects[2]!)).toBe(false);
    expect(rects[0]!.width).toBeCloseTo(fitGrid(3, 1800, 600, 4 / 3, 18, 6).imageWidth);
  });

  it('single: only the active view, as large as fits', () => {
    const rects = layoutViews('single', input(3, 1000, 600, 1));
    expect(rects[0]).toBeNull();
    expect(rects[2]).toBeNull();
    const r = rects[1]!;
    inside(r, 1000, 600);
    expect(r.height).toBeCloseTo(600); // height-bound at 4:3 in 1000x600
    expect(r.width).toBeCloseTo((600 - 18) * (4 / 3));
  });

  it('focus: the active view is larger than every thumbnail, nothing overlaps', () => {
    for (const [w, h] of [[1600, 800], [900, 1000]] as const) {
      const rects = layoutViews('focus', input(4, w, h, 2)) as Rect[];
      expect(rects.every(Boolean)).toBe(true);
      rects.forEach((r) => inside(r, w, h));
      for (let i = 0; i < 4; i++) {
        if (i === 2) continue;
        expect(rects[2]!.width).toBeGreaterThan(2 * rects[i]!.width);
        expect(overlaps(rects[2]!, rects[i]!)).toBe(false);
      }
    }
  });

  it('focus puts the strip where it leaves the big view more room', () => {
    // Wide window: strip beside; tall window: strip below.
    const wide = layoutViews('focus', input(3, 2000, 700)) as Rect[];
    expect(wide[1]!.x).toBeGreaterThanOrEqual(wide[0]!.x + wide[0]!.width);
    const tall = layoutViews('focus', input(3, 800, 1200)) as Rect[];
    expect(tall[1]!.y).toBeGreaterThanOrEqual(tall[0]!.y + tall[0]!.height);
  });

  it('one view is shown alone in every mode; no views or no room gives nothing', () => {
    for (const mode of ['grid', 'focus', 'single'] as const) {
      const [r] = layoutViews(mode, input(1, 800, 600));
      expect(r).not.toBeNull();
    }
    expect(layoutViews('grid', input(0, 800, 600))).toEqual([]);
    expect(layoutViews('focus', input(3, 0, 0))).toEqual([null, null, null]);
  });

  it('cycles Grid → Focus → Single → Grid', () => {
    expect(['grid', 'focus', 'single'].map((m) => nextLayout(m as 'grid'))).toEqual(['focus', 'single', 'grid']);
  });
});
