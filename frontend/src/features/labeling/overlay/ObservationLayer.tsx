/** Observation markers for one view (04 §Observation glyphs). Drawn inside the view's
 * transformed <g>, so positions are in texture coordinates and sizes are divided by the
 * scale to stay constant on screen. Shape carries meaning; color identifies the keypoint. */
import type {Keypoint, Observation} from '../../../api/api';
import {storedToTexture, type ImageGeometry, type Point} from '../views/coords';

export const MARKER_RADIUS_PX = 8;
/** Screen pixels around the point left undrawn, so the labeled pixels stay visible. */
export const MARKER_GAP_PX = 4;

export interface MarkerStyle {
  keypoint: Keypoint;
  /** 1-based number shown beside the marker. */
  number: number;
  color: string;
}

export function ObservationLayer({observations, styles, geometry, scale, activeKeypointId, showNames, override}: {
  observations: readonly Observation[];
  styles: ReadonlyMap<string, MarkerStyle>;
  geometry: ImageGeometry;
  scale: number;
  activeKeypointId: string | null;
  showNames: boolean;
  /** A marker being dragged: drawn at this stored position instead of its saved one. */
  override?: {keypointId: string; point: Point} | null;
}) {
  const k = 1 / scale; // screen px -> texture px
  const r = MARKER_RADIUS_PX * k;
  return (
    <g className="sc-markers">
      {observations.map((o) => {
        const style = styles.get(o.keypoint_id);
        if (!style || o.visibility === 'absent') return null;
        const stored = override?.keypointId === o.keypoint_id ? override.point : o.x !== null && o.y !== null ? {x: o.x, y: o.y} : null;
        if (!stored) return null;
        const {x, y} = storedToTexture(geometry, stored);
        const active = o.keypoint_id === activeKeypointId;
        const accepted = o.origin === 'accepted_prediction' || o.origin === 'accepted_projection';
        const occluded = o.visibility === 'occluded';
        // An open reticle: nothing is drawn within GAP of the point, so the labeled pixels stay
        // visible. Every stroke is drawn twice (dark underlay, then color) to read on any image.
        const gap = MARKER_GAP_PX * k;
        const ring = <circle cx={x} cy={y} r={r} fill="none" />;
        const ticks = (
          <path
            d={`M ${x - r} ${y} H ${x - gap} M ${x + gap} ${y} H ${x + r} M ${x} ${y - r} V ${y - gap} M ${x} ${y + gap} V ${y + r}`}
            fill="none"
          />
        );
        const inner = accepted ? <circle cx={x} cy={y} r={r * 0.6} fill="none" /> : null;
        // Occluded: the lower half of the ring is thick, like a half-filled circle without covering the center.
        const half = occluded ? <path d={`M ${x - r} ${y} A ${r} ${r} 0 0 0 ${x + r} ${y}`} fill="none" /> : null;
        return (
          <g key={o.keypoint_id} data-keypoint={o.keypoint_id} data-x={stored.x} data-y={stored.y} data-visibility={o.visibility}>
            {active && <circle cx={x} cy={y} r={r + 3 * k} fill="none" className="sc-active-ring" strokeWidth={1.5 * k} />}
            <g className="sc-halo" strokeWidth={3 * k} strokeLinecap="butt">
              {ring}
              {ticks}
              {inner}
              {half && <g strokeWidth={5 * k}>{half}</g>}
            </g>
            <g stroke={style.color} strokeWidth={1.5 * k} strokeLinecap="butt">
              {ring}
              {ticks}
              {inner}
              {half && <g strokeWidth={3.5 * k}>{half}</g>}
            </g>
            <text
              x={x - r - 2 * k}
              y={y - r}
              fontSize={10 * k}
              textAnchor="end"
              className="sc-marker-number"
              strokeWidth={3 * k}
              style={{fill: style.color}}
            >
              {style.number}
            </text>
            {showNames && (
              <text x={x + r + 3 * k} y={y - r} fontSize={11 * k} className="sc-marker-name" strokeWidth={3 * k}>
                {style.keypoint.name}
              </text>
            )}
          </g>
        );
      })}
    </g>
  );
}
