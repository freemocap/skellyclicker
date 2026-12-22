/** One labeling view (04 §Rendering stack): a WebGL image and an SVG overlay that share one
 * view transform, with wheel zoom around the cursor, drag to pan, and a cursor readout in
 * stored coordinates. Keyboard zoom/pan reach the active view through `commands`. */
import {useEffect, useLayoutEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode} from 'react';
import {useTranslation} from 'react-i18next';
import type {Video} from '../../../api/api';
import {
  clientToView,
  fitTransform,
  insideImage,
  panBy,
  storedToView,
  viewToStored,
  zoomAt,
  ZOOM_STEP,
  type ImageGeometry,
  type Point,
  type ViewTransform,
} from './coords';
import type {LoadedFrame} from './frameCache';
import {ImageRenderer, isAdjusted, type Adjustments} from './imageRenderer';

export interface ViewCommands {
  zoom(zoomIn: boolean): void;
  /** Pan by a fraction of the view size. */
  pan(fx: number, fy: number): void;
  reset(): void;
}

/** Screen distance a press may move and still count as a click (sfn26 CLICK_SLOP_SCREEN_PX). */
export const CLICK_SLOP_PX = 4;
/** How close (screen px) a press must be to a marker to grab it. */
export const GRAB_RADIUS_PX = 10;

export interface MarkerDrag {
  keypointId: string;
  point: Point;
}

/** Point editing in this view (04 §Interaction model). Absent when the view can't be edited. */
export interface ViewEditing {
  /** False until the view shows exactly the requested frame and its labels are loaded. */
  enabled: boolean;
  /** Placed points in stored coordinates, for grabbing. */
  markers: readonly {keypointId: string; x: number; y: number}[];
  /** Left click: place the active keypoint (moves it if it is already placed). */
  onPlace(point: Point): void;
  /** A marker was dragged to `point`. */
  onMove(keypointId: string, point: Point): void;
  /** Right click: clear the active keypoint in this view. */
  onClear(): void;
}

export interface FrameViewProps {
  video: Video;
  frame: LoadedFrame | null;
  /** The frame this view should show; differs from `frame` while loading. */
  requestedFrame: number | null;
  loading: boolean;
  error?: string;
  active: boolean;
  adjustments: Adjustments;
  onActivate: () => void;
  /** Pointing at the view makes it active (Grid in a synchronized group). Otherwise only a
   * press does: a Focus thumbnail, or a view whose activation changes the frame slider. */
  activateOnHover?: boolean;
  /** Registers this view's keyboard commands (null on unmount). */
  registerCommands: (commands: ViewCommands | null) => void;
  editing?: ViewEditing;
  /** HTML shown over the view's bottom-left corner (e.g. keypoints marked absent). */
  notes?: ReactNode;
  /** Overlay content, drawn in texture coordinates (see coords.ts). `drag` is a marker being
   * dragged, to draw at its new place before it is saved. */
  overlay?: (geometry: ImageGeometry, transform: ViewTransform, drag: MarkerDrag | null) => ReactNode;
}

/** A view's name: its camera, else its file name. */
export function viewLabel(video: Video): string {
  return video.camera_id ?? video.path.split(/[\\/]/).pop() ?? '';
}

function geometryOf(frame: LoadedFrame | null): ImageGeometry | null {
  return frame
    ? {srcWidth: frame.srcWidth, srcHeight: frame.srcHeight, texWidth: frame.bitmap.width, texHeight: frame.bitmap.height}
    : null;
}

export function FrameView({video, frame, requestedFrame, loading, error, active, adjustments, onActivate, activateOnHover = true, registerCommands, editing, notes, overlay}: FrameViewProps) {
  const {t} = useTranslation();
  const container = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const renderer = useRef<ImageRenderer | null>(null);
  const [glError, setGlError] = useState<string | null>(null);
  const [size, setSize] = useState({width: 0, height: 0});
  // `fitted`: follow the view size (fit) until the user zooms or pans.
  const [view, setView] = useState<{t: ViewTransform; fitted: boolean}>({t: {s: 1, tx: 0, ty: 0}, fitted: true});
  const [cursor, setCursor] = useState<Point | null>(null);
  const lastCursor = useRef<Point | null>(null);
  const drag = useRef<{x: number; y: number} | null>(null);
  // A left press: a click (place) or, if it started on a marker and moved, a marker drag.
  const press = useRef<{x: number; y: number; keypointId: string | null; moved: boolean} | null>(null);
  const [markerDrag, setMarkerDrag] = useState<MarkerDrag | null>(null);
  const [hovering, setHovering] = useState<string | null>(null);
  const spaceHeld = useRef(false);
  const geometry = geometryOf(frame);
  const geometryKey = geometry ? `${geometry.texWidth}x${geometry.texHeight}` : '';

  useLayoutEffect(() => {
    const el = container.current!;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setSize({width: entry.contentRect.width, height: entry.contentRect.height});
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    try {
      renderer.current = new ImageRenderer(canvas.current!);
    } catch (e) {
      setGlError(e instanceof Error ? e.message : String(e));
    }
    return () => {
      renderer.current?.dispose();
      renderer.current = null;
    };
  }, []);

  // Refit when the view or image size changes, unless the user has zoomed/panned.
  useEffect(() => {
    if (!geometry || !size.width || !size.height) return;
    setView((v) => (v.fitted ? {t: fitTransform(size.width, size.height, geometry), fitted: true} : v));
    // geometryKey stands for geometry.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [size.width, size.height, geometryKey]);

  useEffect(() => {
    if (!renderer.current) return;
    if (frame) renderer.current.setImage(frame.bitmap);
    else renderer.current.clearImage();
  }, [frame]);

  useEffect(() => {
    renderer.current?.draw(view.t, size.width, size.height, window.devicePixelRatio || 1, adjustments);
  }, [view.t, size.width, size.height, adjustments, frame]);

  const fitScale = geometry && size.width ? fitTransform(size.width, size.height, geometry).s : undefined;
  const zoomAround = (at: Point, factor: number) =>
    setView((v) => ({t: zoomAt(v.t, at, factor, fitScale), fitted: false}));

  // Wheel needs a non-passive listener to stop the page from scrolling.
  useEffect(() => {
    const el = container.current!;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const at = clientToView(el.getBoundingClientRect(), e.clientX, e.clientY);
      // One mouse-wheel notch (deltaY ±100) = one ZOOM_STEP; trackpads send smaller deltas.
      const delta = e.deltaMode === 1 ? e.deltaY * 33 : e.deltaY;
      zoomAround(at, ZOOM_STEP ** Math.max(-3, Math.min(3, -delta / 100)));
    };
    el.addEventListener('wheel', onWheel, {passive: false});
    return () => el.removeEventListener('wheel', onWheel);
  });

  useEffect(() => {
    const down = (e: KeyboardEvent) => e.code === 'Space' && (spaceHeld.current = true);
    const up = (e: KeyboardEvent) => e.code === 'Space' && (spaceHeld.current = false);
    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    return () => {
      window.removeEventListener('keydown', down);
      window.removeEventListener('keyup', up);
    };
  }, []);

  useEffect(() => {
    registerCommands({
      zoom(zoomIn) {
        const at = lastCursor.current ?? {x: size.width / 2, y: size.height / 2};
        zoomAround(at, zoomIn ? ZOOM_STEP : 1 / ZOOM_STEP);
      },
      pan(fx, fy) {
        setView((v) => ({t: panBy(v.t, fx * size.width, fy * size.height), fitted: false}));
      },
      reset() {
        if (geometry) setView({t: fitTransform(size.width, size.height, geometry), fitted: true});
      },
    });
  });
  useEffect(() => () => registerCommands(null), [registerCommands]);

  const viewPoint = (e: ReactPointerEvent) => clientToView(container.current!.getBoundingClientRect(), e.clientX, e.clientY);

  /** The marker nearest `p` (view px) within the grab radius. */
  const markerAt = (p: Point): string | null => {
    if (!geometry || !editing?.enabled) return null;
    let best: string | null = null;
    let bestDistance = GRAB_RADIUS_PX;
    for (const m of editing.markers) {
      const v = storedToView(view.t, geometry, m);
      const d = Math.hypot(v.x - p.x, v.y - p.y);
      if (d <= bestDistance) {
        best = m.keypointId;
        bestDistance = d;
      }
    }
    return best;
  };

  /** Stored point under `p`, kept inside the image (for drags that leave it). */
  const clampedStored = (p: Point): Point => {
    const s = viewToStored(view.t, geometry!, p);
    return {x: Math.min(geometry!.srcWidth - 0.5, Math.max(-0.5, s.x)), y: Math.min(geometry!.srcHeight - 0.5, Math.max(-0.5, s.y))};
  };

  const onPointerDown = (e: ReactPointerEvent) => {
    onActivate();
    if (e.button === 1 || (e.button === 0 && spaceHeld.current)) {
      e.preventDefault();
      drag.current = {x: e.clientX, y: e.clientY};
      container.current!.setPointerCapture(e.pointerId);
    } else if (e.button === 0 && editing?.enabled && geometry) {
      press.current = {x: e.clientX, y: e.clientY, keypointId: markerAt(viewPoint(e)), moved: false};
      container.current!.setPointerCapture(e.pointerId);
    } else if (e.button === 2 && editing?.enabled) {
      editing.onClear();
    }
  };
  const onPointerMove = (e: ReactPointerEvent) => {
    const p = viewPoint(e);
    lastCursor.current = p;
    if (drag.current) {
      const dx = e.clientX - drag.current.x;
      const dy = e.clientY - drag.current.y;
      drag.current = {x: e.clientX, y: e.clientY};
      setView((v) => ({t: panBy(v.t, dx, dy), fitted: false}));
    }
    const pr = press.current;
    if (pr && !pr.moved && Math.hypot(e.clientX - pr.x, e.clientY - pr.y) > CLICK_SLOP_PX) pr.moved = true;
    if (pr?.moved && pr.keypointId && geometry) setMarkerDrag({keypointId: pr.keypointId, point: clampedStored(p)});
    if (geometry) {
      const stored = viewToStored(view.t, geometry, p);
      setCursor(insideImage(geometry, stored) ? stored : null);
    }
    if (!pr) setHovering(markerAt(p));
  };
  const onPointerUp = (e: ReactPointerEvent) => {
    drag.current = null;
    const pr = press.current;
    press.current = null;
    if (!pr || !editing?.enabled || !geometry) return;
    const p = viewPoint(e);
    if (pr.moved && pr.keypointId) {
      editing.onMove(pr.keypointId, clampedStored(p));
    } else if (!pr.moved) {
      const stored = viewToStored(view.t, geometry, p);
      if (insideImage(geometry, stored)) editing.onPlace(stored);
    }
    setMarkerDrag(null);
  };
  const endDrag = () => {
    drag.current = null;
    press.current = null;
    setMarkerDrag(null);
  };

  const zoomPercent = Math.round(view.t.s * 100);
  const stale = frame !== null && requestedFrame !== null && frame.frameIndex !== requestedFrame;

  return (
    <figure className={`sc-view${active ? ' is-active' : ''}`} data-video-id={video.video_id}>
      <figcaption className="sc-view-caption">
        <span className="sc-mono">{viewLabel(video)}</span>
        <span className="sc-view-meta sc-muted tabular">
          {cursor && (
            <span className="sc-readout" data-x={cursor.x} data-y={cursor.y}>
              {cursor.x.toFixed(1)}, {cursor.y.toFixed(1)}
            </span>
          )}
          <span className="sc-zoom">{zoomPercent}%</span>
          <span className="sc-frame-number">{requestedFrame ?? '–'}</span>
        </span>
      </figcaption>
      <div
        ref={container}
        className={`sc-view-surface${hovering || markerDrag ? ' is-grabbing' : ''}${editing && !editing.enabled ? ' is-locked' : ''}`}
        // The transform and source size, for tests and debugging.
        data-s={view.t.s}
        data-tx={view.t.tx}
        data-ty={view.t.ty}
        data-src-width={geometry?.srcWidth}
        data-src-height={geometry?.srcHeight}
        data-frame-index={frame?.frameIndex}
        onPointerEnter={activateOnHover ? onActivate : undefined}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={endDrag}
        onPointerLeave={() => {
          setCursor(null);
          lastCursor.current = null;
        }}
        onContextMenu={(e) => e.preventDefault()}
        onAuxClick={(e) => e.preventDefault()}
      >
        <canvas ref={canvas} className="sc-view-canvas" />
        {geometry && overlay && (
          <svg className="sc-view-overlay" width={size.width} height={size.height}>
            <g transform={`translate(${view.t.tx} ${view.t.ty}) scale(${view.t.s})`}>{overlay(geometry, view.t, markerDrag)}</g>
          </svg>
        )}
        <div className="sc-view-badges">
          {isAdjusted(adjustments) && <span className="sc-badge-pill">{t('label.adjusted')}</span>}
          {(loading || stale) && <span className="sc-badge-pill">{t('label.loadingFrame')}</span>}
        </div>
        {notes && <div className="sc-view-notes">{notes}</div>}
        {glError && <p className="sc-notice sc-notice-danger sc-view-message">{t('label.webglError', {message: glError})}</p>}
        {error && <p className="sc-notice sc-notice-danger sc-view-message">{t('label.frameError')}: {error}</p>}
        {requestedFrame === null && <p className="sc-muted sc-view-message">{t('label.noFrame')}</p>}
      </div>
    </figure>
  );
}
