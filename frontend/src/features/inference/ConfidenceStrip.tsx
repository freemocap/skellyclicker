/** The timeline's confidence strip (08): for the active view, how much of each predicted frame
 * the model is sure of (share of keypoints at least the accept threshold). Red frames are the
 * ones worth labeling. Drawn like the status lane: a canvas, worst value per pixel column. */
import {useEffect, useMemo, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {usePredictionSummaryQuery} from '../../api/api';
import {THUMB_INSET_PX} from '../labeling/StatusLane';
import {token} from '../../styles/tokens';

/** Share of confident keypoints → status token: danger (under half), warning, success (all). */
function tokenOf(share: number): `--${string}` {
  if (share >= 0.999) return '--color-success';
  if (share >= 0.5) return '--color-warning';
  return '--color-danger';
}

export function ConfidenceStrip({runId, videoId, minConfidence, start, stop, positionOf, onSeek}: {
  runId: string;
  videoId: string;
  minConfidence: number;
  start: number;
  /** Exclusive. */
  stop: number;
  /** Slider position of one of the video's frames (null: not on the timeline). */
  positionOf: (frameIndex: number) => number | null;
  onSeek: (position: number) => void;
}) {
  const {t} = useTranslation();
  const summary = usePredictionSummaryQuery({runId, videoId, minConfidence});
  const canvas = useRef<HTMLCanvasElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = canvas.current!;
    const observer = new ResizeObserver(([entry]) => entry && setWidth(entry.contentRect.width));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const points = useMemo(() => {
    const out: [number, number][] = [];
    const s = summary.data;
    if (!s) return out;
    s.frames.forEach((f, i) => {
      const p = positionOf(f);
      if (p !== null) out.push([p, s.confident[i] ?? 0]);
    });
    return out;
  }, [summary.data, positionOf]);
  const low = points.filter(([, share]) => share < 0.5).length;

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
    const span = Math.max(1, stop - 1 - start);
    const inner = Math.max(0, width - 2 * THUMB_INSET_PX);
    const columns = new Map<number, number>();
    for (const [p, share] of points) {
      const x = Math.floor(THUMB_INSET_PX + ((p - start) / span) * inner);
      columns.set(x, Math.min(share, columns.get(x) ?? 1));
    }
    const colors = new Map<string, string>();
    for (const [x, share] of columns) {
      const name = tokenOf(share);
      if (!colors.has(name)) colors.set(name, token(name));
      ctx.fillStyle = colors.get(name)!;
      ctx.fillRect(x, 0, 1, height);
    }
  }, [width, start, stop, points]);

  return (
    <canvas
      ref={canvas}
      className="sc-confidence-strip"
      role="img"
      aria-label={t('predictions.strip', {count: points.length, low})}
      data-predicted={points.length}
      data-low={low}
      onPointerDown={(e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        const inner = Math.max(1, rect.width - 2 * THUMB_INSET_PX);
        const f = Math.min(1, Math.max(0, (e.clientX - rect.left - THUMB_INSET_PX) / inner));
        onSeek(Math.round(start + f * Math.max(0, stop - 1 - start)));
      }}
    />
  );
}
