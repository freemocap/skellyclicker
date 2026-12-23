/** Projection suggestions in one view (05, 04 §Observation glyphs): where a keypoint labeled in
 * two or more other views projects here. A dashed ring in the keypoint's color, never filled,
 * so it can't be mistaken for a label; `y` accepts it. Not stored until accepted. */
import type {MarkerStyle} from '../labeling/overlay/ObservationLayer';
import {storedToTexture, type ImageGeometry} from '../labeling/views/coords';
import type {Vec2} from './camera-geometry';

const RADIUS_PX = 7;

export function ProjectionLayer({projections, styles, geometry, scale, showNames, activeKeypointId}: {
  /** keypoint_id → projected position (stored pixels). */
  projections: ReadonlyMap<string, Vec2>;
  styles: ReadonlyMap<string, MarkerStyle>;
  geometry: ImageGeometry;
  scale: number;
  showNames: boolean;
  activeKeypointId: string | null;
}) {
  const k = 1 / scale;
  const r = RADIUS_PX * k;
  return (
    <g className="sc-projections">
      {[...projections].map(([keypointId, [px, py]]) => {
        const style = styles.get(keypointId);
        if (!style) return null;
        const {x, y} = storedToTexture(geometry, {x: px, y: py});
        const dash = `${2.5 * k} ${2 * k}`;
        return (
          <g key={keypointId} data-projection={keypointId} data-x={px} data-y={py}>
            {keypointId === activeKeypointId && <circle cx={x} cy={y} r={r + 3 * k} fill="none" className="sc-active-ring" strokeWidth={1 * k} strokeDasharray={dash} />}
            <circle cx={x} cy={y} r={r} fill="none" className="sc-halo" strokeWidth={3 * k} />
            <circle cx={x} cy={y} r={r} fill="none" stroke={style.color} strokeWidth={1.5 * k} strokeDasharray={dash} />
            <circle cx={x} cy={y} r={1 * k} fill={style.color} />
            {showNames && (
              <text x={x + r + 3 * k} y={y + r + 9 * k} fontSize={10 * k} className="sc-marker-name sc-projection-name" strokeWidth={3 * k}>
                {style.keypoint.name}
              </text>
            )}
          </g>
        );
      })}
    </g>
  );
}
