import {describe, expect, it} from 'vitest';
import {
  MAX_SCALE,
  fitTransform,
  insideImage,
  panBy,
  sdkOverlayToStored,
  storedToSdkOverlay,
  storedToView,
  viewToStored,
  zoomAt,
  type ImageGeometry,
  type ViewTransform,
} from '../../src/features/labeling/views/coords';

const full: ImageGeometry = {srcWidth: 640, srcHeight: 480, texWidth: 640, texHeight: 480};
const half: ImageGeometry = {srcWidth: 640, srcHeight: 480, texWidth: 320, texHeight: 240};

describe('coords', () => {
  it('puts pixel centers at integers', () => {
    const t: ViewTransform = {s: 1, tx: 0, ty: 0};
    // View point (0.5, 0.5) is the center of the top-left texel -> stored (0, 0).
    expect(viewToStored(t, full, {x: 0.5, y: 0.5})).toEqual({x: 0, y: 0});
    // The image's top-left corner is stored (-0.5, -0.5).
    expect(viewToStored(t, full, {x: 0, y: 0})).toEqual({x: -0.5, y: -0.5});
  });

  it('maps a downscaled texture back to source pixels', () => {
    const t: ViewTransform = {s: 2, tx: 0, ty: 0}; // 320-px texture shown at 640 CSS px
    expect(viewToStored(t, half, {x: 1, y: 1})).toEqual({x: 0.5, y: 0.5});
    expect(viewToStored(t, half, {x: 640, y: 480})).toEqual({x: 639.5, y: 479.5});
  });

  it('round-trips at many zoom/pan states and both texture sizes', () => {
    for (const g of [full, half]) {
      for (const s of [0.1, 0.37, 1, 2.5, 13, 40]) {
        for (const [tx, ty] of [[0, 0], [-123.4, 56.7], [900, -40]] as const) {
          const t = {s, tx, ty};
          for (const p of [{x: 0, y: 0}, {x: 101.25, y: 7.5}, {x: 639, y: 479}]) {
            const back = viewToStored(t, g, storedToView(t, g, p));
            expect(back.x).toBeCloseTo(p.x, 9);
            expect(back.y).toBeCloseTo(p.y, 9);
          }
        }
      }
    }
  });

  it('fits and centers', () => {
    const t = fitTransform(1000, 500, full); // height-limited
    expect(t.s).toBeCloseTo(500 / 480);
    expect(t.ty).toBeCloseTo(0);
    expect(t.tx).toBeCloseTo((1000 - 640 * t.s) / 2);
  });

  it('zooms around a fixed point and clamps', () => {
    const t = fitTransform(800, 600, full);
    const at = {x: 300, y: 222};
    const before = viewToStored(t, full, at);
    const z = zoomAt(t, at, 3.3);
    const after = viewToStored(z, full, at);
    expect(after.x).toBeCloseTo(before.x, 9);
    expect(after.y).toBeCloseTo(before.y, 9);
    let big = t;
    for (let i = 0; i < 200; i++) big = zoomAt(big, at, 1.1);
    expect(big.s).toBe(MAX_SCALE);
    // Zooming out stops at the smaller of 0.1x and the fit scale.
    let small = t;
    for (let i = 0; i < 200; i++) small = zoomAt(small, at, 1 / 1.1, 0.05);
    expect(small.s).toBeCloseTo(0.05);
  });

  it('pans', () => {
    expect(panBy({s: 2, tx: 1, ty: 1}, 10, -5)).toEqual({s: 2, tx: 11, ty: -4});
  });

  it('knows the image bounds', () => {
    expect(insideImage(full, {x: -0.5, y: 0})).toBe(true);
    expect(insideImage(full, {x: 639.49, y: 479.49})).toBe(true);
    expect(insideImage(full, {x: 639.5, y: 0})).toBe(false);
    expect(insideImage(full, {x: -0.51, y: 0})).toBe(false);
  });

  it('converts to and from the SDK overlay convention', () => {
    expect(storedToSdkOverlay({x: 0, y: 0})).toEqual({x: 0.5, y: 0.5});
    expect(sdkOverlayToStored({x: 0.5, y: 10.5})).toEqual({x: 0, y: 10});
  });
});

import {stepBrightness, stepContrast} from '../../src/features/labeling/state';

describe('adjustment steps (as in the current app)', () => {
  it('steps contrast by 0.1 below 1 and by 1 above', () => {
    expect(stepContrast(1, true)).toBe(2);
    expect(stepContrast(2, false)).toBe(1);
    expect(stepContrast(1, false)).toBe(0.9);
    expect(stepContrast(0.9, true)).toBe(1);
    expect(stepContrast(10, true)).toBe(10);
    expect(stepContrast(0.1, false)).toBe(0.1);
  });
  it('steps brightness by 10/255 within ±1', () => {
    expect(stepBrightness(0, true)).toBeCloseTo(10 / 255);
    expect(stepBrightness(0.99, true)).toBe(1);
  });
});
