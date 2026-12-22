/** The only screen ↔ image mapping (04 §Zoom, pan and coordinate mapping). Rendering (WebGL
 * and SVG) and hit-testing all use these functions, so they can't drift apart.
 *
 * Spaces:
 * - client: PointerEvent clientX/clientY (CSS px).
 * - view:   CSS px relative to the view's top-left corner.
 * - texture: corner convention in the displayed texture; texel (0,0) spans [0,1)×[0,1).
 * - stored: canonical source-image pixels, pixel centers at integers (README §4, 02); what
 *           labels store and exports read.
 *
 * view = texture * s + (tx, ty). Stored = texture * (src / tex) - 0.5.
 */

export interface ViewTransform {
  /** CSS px per texture px. */
  s: number;
  tx: number;
  ty: number;
}

/** Source (stored) and displayed texture sizes; they differ only for a downscaled frame. */
export interface ImageGeometry {
  srcWidth: number;
  srcHeight: number;
  texWidth: number;
  texHeight: number;
}

export interface Point {
  x: number;
  y: number;
}

export const MIN_SCALE = 0.1;
export const MAX_SCALE = 40;
/** Same step factor as the current app (ZOOM_STEP 1.1). */
export const ZOOM_STEP = 1.1;

export function viewToTexture(t: ViewTransform, p: Point): Point {
  return {x: (p.x - t.tx) / t.s, y: (p.y - t.ty) / t.s};
}

export function textureToView(t: ViewTransform, p: Point): Point {
  return {x: p.x * t.s + t.tx, y: p.y * t.s + t.ty};
}

export function textureToStored(g: ImageGeometry, p: Point): Point {
  return {x: p.x * (g.srcWidth / g.texWidth) - 0.5, y: p.y * (g.srcHeight / g.texHeight) - 0.5};
}

export function storedToTexture(g: ImageGeometry, p: Point): Point {
  return {x: (p.x + 0.5) * (g.texWidth / g.srcWidth), y: (p.y + 0.5) * (g.texHeight / g.srcHeight)};
}

export function clientToView(rect: {left: number; top: number}, clientX: number, clientY: number): Point {
  return {x: clientX - rect.left, y: clientY - rect.top};
}

export function viewToStored(t: ViewTransform, g: ImageGeometry, p: Point): Point {
  return textureToStored(g, viewToTexture(t, p));
}

export function storedToView(t: ViewTransform, g: ImageGeometry, p: Point): Point {
  return textureToView(t, storedToTexture(g, p));
}

/** Whether a stored point lies on the image (pixel edges at -0.5 and size - 0.5). */
export function insideImage(g: ImageGeometry, p: Point): boolean {
  return p.x >= -0.5 && p.y >= -0.5 && p.x < g.srcWidth - 0.5 && p.y < g.srcHeight - 0.5;
}

/** The transform that shows the whole texture centered in a view of this size. */
export function fitTransform(viewWidth: number, viewHeight: number, g: ImageGeometry): ViewTransform {
  const s = Math.min(viewWidth / g.texWidth, viewHeight / g.texHeight);
  if (!(s > 0) || !Number.isFinite(s)) return {s: 1, tx: 0, ty: 0};
  return {s, tx: (viewWidth - g.texWidth * s) / 2, ty: (viewHeight - g.texHeight * s) / 2};
}

/** Zoom by `factor` keeping the image point under view point `at` fixed. The scale is
 * clamped to [min(MIN_SCALE, fit), MAX_SCALE] so a fitted view can always be reached. */
export function zoomAt(t: ViewTransform, at: Point, factor: number, fitScale = MIN_SCALE): ViewTransform {
  const s = Math.min(MAX_SCALE, Math.max(Math.min(MIN_SCALE, fitScale), t.s * factor));
  const k = s / t.s;
  return {s, tx: at.x - (at.x - t.tx) * k, ty: at.y - (at.y - t.ty) * k};
}

export function panBy(t: ViewTransform, dx: number, dy: number): ViewTransform {
  return {s: t.s, tx: t.tx + dx, ty: t.ty + dy};
}

/** `@freemocap/ui` image overlays use an SVG viewBox "0 0 W H" in source pixels, where the
 * top-left pixel's center is (0.5, 0.5). Ours is (0, 0). Convert only here. */
export function storedToSdkOverlay(p: Point): Point {
  return {x: p.x + 0.5, y: p.y + 0.5};
}

export function sdkOverlayToStored(p: Point): Point {
  return {x: p.x - 0.5, y: p.y - 0.5};
}
