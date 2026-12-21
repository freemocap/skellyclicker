/** The timeline's summary lane (04 §Labeling progress): one tick per labeled slider position,
 * colored by its worst status, and queued frames marked above it. Drawn to a canvas, so it
 * stays cheap at 100k frames; several positions per pixel show the worst. Clicking seeks. */
import {useEffect, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {LANE_ORDER, type FrameStatus} from './progress';

/** Tick colors, matching the status chips. */
export const STATUS_COLORS: Record<FrameStatus, string> = {
  flagged: '#e90',
  in_progress: '#d4c04a',
  complete: '#3a9',
  skipped: '#777',
};
const QUEUE_COLOR = '#5aa9e6';
/** The slider's thumb radius: the track's ends are this far in from the input's edges. */
export const THUMB_INSET_PX = 8;

export function StatusLane({start, stop, current, statuses, queued, onSeek}: {
  start: number;
  /** Exclusive. */
  stop: number;
  current: number;
  statuses: ReadonlyMap<number, FrameStatus>;
  queued: ReadonlySet<number>;
  onSeek: (position: number) => void;
}) {
  const {t} = useTranslation();
  const canvas = useRef<HTMLCanvasElement>(null);
  const [width, setWidth] = useState(0);

  useEffect(() => {
    const el = canvas.current!;
    const observer = new ResizeObserver(([entry]) => entry && setWidth(entry.contentRect.width));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const span = Math.max(1, stop - 1 - start);
  const xOf = (p: number) => THUMB_INSET_PX + ((p - start) / span) * Math.max(0, width - 2 * THUMB_INSET_PX);

  useEffect(() => {
    const el = canvas.current!;
    const dpr = window.devicePixelRatio || 1;
    const height = el.clientHeight;
    el.width = Math.max(1, Math.round(width * dpr));
    el.height = Math.max(1, Math.round(height * dpr));
    const ctx = el.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    // Worst status per pixel column, so a flagged frame is never hidden by complete neighbours.
    const columns = new Map<number, FrameStatus>();
    for (const [p, s] of statuses) {
      const x = Math.floor(xOf(p));
      const prev = columns.get(x);
      if (prev === undefined || LANE_ORDER.indexOf(s) < LANE_ORDER.indexOf(prev)) columns.set(x, s);
    }
    for (const [x, s] of columns) {
      ctx.fillStyle = STATUS_COLORS[s];
      ctx.fillRect(x, 4, 2, height - 4);
    }
    ctx.fillStyle = QUEUE_COLOR;
    for (const p of queued) ctx.fillRect(Math.floor(xOf(p)), 0, 2, 3);
    ctx.fillStyle = 'rgba(255, 255, 255, .8)';
    ctx.fillRect(Math.floor(xOf(current)), 0, 1, height);
    // xOf depends only on width/start/stop, listed below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [width, start, stop, current, statuses, queued]);

  return (
    <canvas
      ref={canvas}
      className="sc-status-lane"
      role="img"
      aria-label={t('progress.lane', {labeled: statuses.size, queued: queued.size})}
      data-labeled={statuses.size}
      data-queued={queued.size}
      onPointerDown={(e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        const f = (e.clientX - rect.left - THUMB_INSET_PX) / Math.max(1, rect.width - 2 * THUMB_INSET_PX);
        onSeek(Math.round(start + Math.min(1, Math.max(0, f)) * span));
      }}
    />
  );
}
