/** Reading what a labeling view shows: its transform and the pixels on screen. */
import type {Locator, Page} from '@playwright/test';

export interface SurfaceShot {
  width: number;
  data: number[];
  s: number;
  tx: number;
  ty: number;
}

/** What one view shows on screen (a screenshot), with its view transform. */
export async function shoot(page: Page, surface: Locator): Promise<SurfaceShot> {
  const attrs = await surface.evaluate((el) => ({s: Number(el.dataset.s), tx: Number(el.dataset.tx), ty: Number(el.dataset.ty)}));
  const png = (await surface.screenshot()).toString('base64');
  const pixels = await page.evaluate(async (b64) => {
    const img = new Image();
    img.src = `data:image/png;base64,${b64}`;
    await img.decode();
    const canvas = document.createElement('canvas');
    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
    const ctx = canvas.getContext('2d')!;
    ctx.drawImage(img, 0, 0);
    return {width: img.naturalWidth, data: Array.from(ctx.getImageData(0, 0, img.naturalWidth, img.naturalHeight).data)};
  }, png);
  return {...pixels, ...attrs};
}

export async function transformOf(surface: Locator): Promise<{s: number; tx: number; ty: number}> {
  return surface.evaluate((el) => ({s: Number(el.dataset.s), tx: Number(el.dataset.tx), ty: Number(el.dataset.ty)}));
}

/** Brightness at stored image point (x, y) in a shot: stored -> view via the transform. */
export function lumaAt(shot: SurfaceShot, x: number, y: number): number {
  const vx = Math.floor((x + 0.5) * shot.s + shot.tx);
  const vy = Math.floor((y + 0.5) * shot.s + shot.ty);
  const i = (vy * shot.width + vx) * 4;
  return 0.299 * shot.data[i]! + 0.587 * shot.data[i + 1]! + 0.114 * shot.data[i + 2]!;
}

/** Screen position (page px) of stored image point `p` in a view surface. */
export async function screenOf(surface: Locator, p: {x: number; y: number}): Promise<{x: number; y: number}> {
  const box = (await surface.boundingBox())!;
  const t = await transformOf(surface);
  return {x: box.x + (p.x + 0.5) * t.s + t.tx, y: box.y + (p.y + 0.5) * t.s + t.ty};
}
