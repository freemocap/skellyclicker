/** Reads the frame-index barcode from RGBA pixels: a port of
 * skellyclicker_frames.testing.barcode.read_barcode (keep the two in step). */
export const BLOCK_SIZE = 16;
export const COLUMNS = 32;
export const ROWS = 4;
export const ORIGIN = [8, 8] as const;

export function readBarcode(rgba: Uint8ClampedArray | number[], width: number): number {
  const inset = BLOCK_SIZE / 4;
  const rows: number[][] = [];
  for (let r = 0; r < ROWS; r++) {
    const row: number[] = [];
    for (let c = 0; c < COLUMNS; c++) {
      const x0 = ORIGIN[0] + c * BLOCK_SIZE + inset;
      const y0 = ORIGIN[1] + r * BLOCK_SIZE + inset;
      let sum = 0;
      let n = 0;
      for (let y = y0; y < y0 + BLOCK_SIZE - 2 * inset; y++) {
        for (let x = x0; x < x0 + BLOCK_SIZE - 2 * inset; x++) {
          const i = (y * width + x) * 4;
          sum += 0.299 * rgba[i]! + 0.587 * rgba[i + 1]! + 0.114 * rgba[i + 2]!;
          n++;
        }
      }
      row.push(sum / n >= 128 ? 1 : 0);
    }
    rows.push(row);
  }
  const [r0, r1, r2, r3] = rows as [number[], number[], number[], number[]];
  const same = (a: number[], b: number[]) => a.every((v, i) => v === b[i]);
  if (!same(r0, r2) || !same(r1, r3) || !r0.every((v, i) => v === 1 - r1[i]!)) {
    throw new Error('barcode rows disagree');
  }
  return r0.reduce((value, bit) => value * 2 + bit, 0);
}

/** Same decoding from any image source: `luma(x, y)` returns brightness 0..255 at stored
 * image coordinates (pixel centers at integers). Samples each block's center. */
export function readBarcodeWith(luma: (x: number, y: number) => number): number {
  const rows: number[][] = [];
  for (let r = 0; r < ROWS; r++) {
    const row: number[] = [];
    for (let c = 0; c < COLUMNS; c++) {
      const x = ORIGIN[0] + c * BLOCK_SIZE + (BLOCK_SIZE - 1) / 2;
      const y = ORIGIN[1] + r * BLOCK_SIZE + (BLOCK_SIZE - 1) / 2;
      row.push(luma(x, y) >= 128 ? 1 : 0);
    }
    rows.push(row);
  }
  const [r0, r1, r2, r3] = rows as [number[], number[], number[], number[]];
  const same = (a: number[], b: number[]) => a.every((v, i) => v === b[i]);
  if (!same(r0, r2) || !same(r1, r3) || !r0.every((v, i) => v === 1 - r1[i]!)) throw new Error('barcode rows disagree');
  return r0.reduce((value, bit) => value * 2 + bit, 0);
}

/** Bright pixel of frame `index` (port of barcode.bright_pixel_location). */
export function brightPixel(index: number, width: number, height: number): {x: number; y: number} {
  const margin = 16;
  const top = ORIGIN[1] + ROWS * BLOCK_SIZE + margin;
  return {x: margin + ((index * 97) % (width - 2 * margin)), y: top + ((index * 61) % (height - top - margin))};
}
