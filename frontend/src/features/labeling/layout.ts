/** Fitting N views into the workspace without scrolling. */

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
