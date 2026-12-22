/** Placing a group's views in the workspace without scrolling (04 §Layout).
 *
 * - Grid: all views the same size, as large as fits.
 * - Focus: the active view large, the others as thumbnails in a strip (below or beside it,
 *   whichever leaves the large view bigger).
 * - Single: only the active view.
 */

export type LayoutMode = 'grid' | 'focus' | 'single';
export const LAYOUT_MODES: readonly LayoutMode[] = ['grid', 'focus', 'single'];

export interface GridFit {
  cols: number;
  rows: number;
  /** Size of each tile's image area, in CSS pixels. */
  imageWidth: number;
  imageHeight: number;
}

/** The grid (columns × rows) that shows `n` images of aspect `aspect` (width / height) as
 * large as possible inside `width` × `height`. Each tile also needs `captionHeight` above
 * its image; tiles are `gap` apart. */
export function fitGrid(n: number, width: number, height: number, aspect: number, captionHeight = 0, gap = 0): GridFit {
  let best: GridFit = {cols: 1, rows: Math.max(1, n), imageWidth: 0, imageHeight: 0};
  if (n <= 0 || width <= 0 || height <= 0 || !(aspect > 0)) return best;
  for (let cols = 1; cols <= n; cols++) {
    const rows = Math.ceil(n / cols);
    const cellWidth = (width - gap * (cols - 1)) / cols;
    const cellHeight = (height - gap * (rows - 1)) / rows - captionHeight;
    if (cellWidth <= 0 || cellHeight <= 0) continue;
    const imageWidth = Math.min(cellWidth, cellHeight * aspect);
    if (imageWidth > best.imageWidth) best = {cols, rows, imageWidth, imageHeight: imageWidth / aspect};
  }
  return best;
}

/** A view's box (caption + image), in CSS pixels from the views area's top left. */
export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface LayoutInput {
  width: number;
  height: number;
  /** Each view's aspect ratio (width / height), in view order. */
  aspects: readonly number[];
  /** Index of the active view. */
  active: number;
  captionHeight: number;
  gap: number;
}

/** Thumbnail strip thickness for Focus: a share of the area, within limits (CSS px). */
const STRIP_SHARE = 0.22;
const STRIP_MIN = 70;
const STRIP_MAX = 260;

/** Where each view goes for `mode`; null for a view that is not shown. */
export function layoutViews(mode: LayoutMode, input: LayoutInput): (Rect | null)[] {
  const {width, height, aspects, captionHeight: cap, gap} = input;
  const n = aspects.length;
  if (n === 0) return [];
  const active = Math.min(n - 1, Math.max(0, input.active));
  const area: Rect = {x: 0, y: 0, width, height};

  if (mode === 'single' || n === 1) {
    return aspects.map((a, i) => (i === active ? fitOne(area, a, cap) : null));
  }
  if (mode === 'grid') return gridIn(area, aspects.length, meanAspect(aspects), cap, gap);

  // Focus: try the strip below and beside the large view; keep whichever gives it more room.
  const others = aspects.map((_, i) => i).filter((i) => i !== active);
  const thumbAspect = meanAspect(others.map((i) => aspects[i]!));
  const options = [
    (() => {
      const t = clamp(height * STRIP_SHARE, STRIP_MIN, STRIP_MAX);
      return {main: {x: 0, y: 0, width, height: height - t - gap}, strip: {x: 0, y: height - t, width, height: t}};
    })(),
    (() => {
      const t = clamp(width * STRIP_SHARE, STRIP_MIN, STRIP_MAX);
      return {main: {x: 0, y: 0, width: width - t - gap, height}, strip: {x: width - t, y: 0, width: t, height}};
    })(),
  ].map(({main, strip}) => ({main: fitOne(main, aspects[active]!, cap), strip}));
  const best = options.reduce((a, b) => (area_(b.main) > area_(a.main) ? b : a));
  const thumbs = gridIn(best.strip, others.length, thumbAspect, cap, gap);
  const out: (Rect | null)[] = aspects.map(() => null);
  out[active] = best.main;
  others.forEach((i, k) => (out[i] = thumbs[k] ?? null));
  return out;
}

/** The largest box of image aspect `aspect` plus a caption that fits in `box`, centered. */
function fitOne(box: Rect, aspect: number, cap: number): Rect | null {
  const imageHeightRoom = box.height - cap;
  if (box.width <= 0 || imageHeightRoom <= 0 || !(aspect > 0)) return null;
  const w = Math.min(box.width, imageHeightRoom * aspect);
  const h = w / aspect + cap;
  return {x: box.x + (box.width - w) / 2, y: box.y + (box.height - h) / 2, width: w, height: h};
}

/** `n` equal tiles in `box` (fitGrid), the whole grid centered; rows fill left to right. */
function gridIn(box: Rect, n: number, aspect: number, cap: number, gap: number): (Rect | null)[] {
  const fit = fitGrid(n, box.width, box.height, aspect, cap, gap);
  if (fit.imageWidth <= 0) return Array.from({length: n}, () => null);
  const tileHeight = fit.imageHeight + cap;
  const totalWidth = fit.cols * fit.imageWidth + (fit.cols - 1) * gap;
  const totalHeight = fit.rows * tileHeight + (fit.rows - 1) * gap;
  const x0 = box.x + (box.width - totalWidth) / 2;
  const y0 = box.y + (box.height - totalHeight) / 2;
  return Array.from({length: n}, (_, i) => ({
    x: x0 + (i % fit.cols) * (fit.imageWidth + gap),
    y: y0 + Math.floor(i / fit.cols) * (tileHeight + gap),
    width: fit.imageWidth,
    height: tileHeight,
  }));
}

function meanAspect(aspects: readonly number[]): number {
  const valid = aspects.filter((a) => a > 0);
  return valid.length ? valid.reduce((s, a) => s + a, 0) / valid.length : 1;
}

function area_(r: Rect | null): number {
  return r ? r.width * r.height : 0;
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

/** The next layout in Grid → Focus → Single order (the cycle shortcut). */
export function nextLayout(mode: LayoutMode): LayoutMode {
  return LAYOUT_MODES[(LAYOUT_MODES.indexOf(mode) + 1) % LAYOUT_MODES.length]!;
}
