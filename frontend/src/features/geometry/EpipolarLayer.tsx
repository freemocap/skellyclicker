/** Epipolar guides in one view (05 §Epipolar guides): for the active keypoint, one curve per
 * other calibrated view that has it placed, in that view's color. The point belongs on every
 * curve; where two curves cross is a strong placement hint. Curves bend with lens distortion
 * and are clipped to the image. */
import {useMemo} from 'react';
import {storedToTexture, type ImageGeometry} from '../labeling/views/coords';
import {epipolarPolylines, pixelRay, type Camera, type Vec2} from './camera-geometry';

export interface EpipolarSource {
  videoId: string;
  camera: Camera;
  /** The keypoint in that view, stored pixel coordinates. */
  pixel: Vec2;
  color: string;
  label: string;
}

export function EpipolarLayer({target, sources, near, far, geometry, scale}: {
  target: Camera;
  sources: readonly EpipolarSource[];
  near: number;
  far: number;
  geometry: ImageGeometry;
  scale: number;
}) {
  const curves = useMemo(
    () =>
      sources.map((s) => ({
        source: s,
        lines: epipolarPolylines(target, pixelRay(s.camera, s.pixel), near, far),
      })),
    [sources, target, near, far],
  );
  const k = 1 / scale;
  const clipId = `sc-epi-clip-${target.id.replace(/[^a-zA-Z0-9_-]/g, '_')}`;
  const toPoints = (line: readonly Vec2[]) =>
    line
      .map(([x, y]) => {
        const p = storedToTexture(geometry, {x, y});
        return `${p.x},${p.y}`;
      })
      .join(' ');
  return (
    <g className="sc-epipolar" data-epipolar-count={curves.filter((c) => c.lines.length).length}>
      <defs>
        <clipPath id={clipId}>
          <rect x={0} y={0} width={geometry.texWidth} height={geometry.texHeight} />
        </clipPath>
      </defs>
      <g clipPath={`url(#${clipId})`}>
        {curves.map(({source, lines}) => {
          const label = labelPoint(lines, geometry);
          return (
            <g key={source.videoId} data-epipolar-from={source.videoId}>
              {lines.map((line, i) => (
                <g key={i}>
                  <polyline points={toPoints(line)} fill="none" stroke="rgba(0,0,0,0.6)" strokeWidth={3 * k} />
                  <polyline points={toPoints(line)} fill="none" stroke={source.color} strokeWidth={1.25 * k} strokeDasharray={`${6 * k} ${3 * k}`} />
                </g>
              ))}
              {label && (
                <text x={label.x + 4 * k} y={label.y - 4 * k} fontSize={10 * k} fill={source.color} className="sc-epipolar-label" strokeWidth={3 * k}>
                  {source.label}
                </text>
              )}
            </g>
          );
        })}
      </g>
    </g>
  );
}

/** Where to name a curve: its first point inside the image, a little in from the edge. */
function labelPoint(lines: readonly (readonly Vec2[])[], g: ImageGeometry): {x: number; y: number} | null {
  const margin = 12;
  for (const line of lines) {
    for (const [x, y] of line) {
      if (x > margin && y > margin + 10 && x < g.srcWidth - margin - 60 && y < g.srcHeight - margin) return storedToTexture(g, {x, y});
    }
  }
  return null;
}
