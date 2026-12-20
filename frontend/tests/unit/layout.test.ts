import {describe, expect, it} from 'vitest';
import {fitGrid} from '../../src/features/labeling/layout';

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
