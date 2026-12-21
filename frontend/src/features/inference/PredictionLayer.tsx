/** Model predictions for one view (08 §Accept & correct, 04 §Observation glyphs): a diamond
 * per keypoint in the keypoint's color, so they never look like labels (circles). Dashed:
 * below the confidence threshold (`v` won't accept it). Faded: the keypoint already has a
 * label here (a label always wins). A diamond can be dragged to accept it where it's dropped. */
import type {PredictedPoint} from '../../api/api';
import type {MarkerStyle} from '../labeling/overlay/ObservationLayer';
import {storedToTexture, type ImageGeometry, type Point} from '../labeling/views/coords';

export const PREDICTION_PREFIX = 'pred:';
const SIZE_PX = 7;

export function PredictionLayer({points, styles, geometry, scale, minConfidence, labeled, showNames, override}: {
  points: readonly PredictedPoint[];
  styles: ReadonlyMap<string, MarkerStyle>;
  geometry: ImageGeometry;
  scale: number;
  minConfidence: number;
  /** Keypoints that already have a label in this view. */
  labeled: ReadonlySet<string>;
  showNames: boolean;
  /** A diamond being dragged (its keypoint id has PREDICTION_PREFIX). */
  override?: {keypointId: string; point: Point} | null;
}) {
  const k = 1 / scale;
  const s = SIZE_PX * k;
  return (
    <g className="sc-predictions">
      {points.map((p) => {
        const style = styles.get(p.keypoint_id);
        if (!style) return null;
        const dragged = override?.keypointId === PREDICTION_PREFIX + p.keypoint_id ? override.point : null;
        const {x, y} = storedToTexture(geometry, dragged ?? {x: p.x, y: p.y});
        const low = p.confidence < minConfidence;
        const d = `M ${x} ${y - s} L ${x + s} ${y} L ${x} ${y + s} L ${x - s} ${y} Z`;
        return (
          <g
            key={p.keypoint_id}
            data-prediction={p.keypoint_id}
            data-x={p.x}
            data-y={p.y}
            data-confidence={p.confidence}
            opacity={labeled.has(p.keypoint_id) && !dragged ? 0.35 : 1}
          >
            <path d={d} fill="none" stroke="rgba(0,0,0,0.75)" strokeWidth={3 * k} />
            <path d={d} fill="none" stroke={style.color} strokeWidth={1.5 * k} strokeDasharray={low ? `${2 * k} ${2 * k}` : undefined} />
            <circle cx={x} cy={y} r={1.2 * k} fill={style.color} />
            {showNames && (
              <text x={x + s + 3 * k} y={y + s + 9 * k} fontSize={10 * k} className="sc-marker-name sc-prediction-name" strokeWidth={3 * k}>
                {style.keypoint.name} {Math.round(p.confidence * 100)}%
              </text>
            )}
          </g>
        );
      })}
    </g>
  );
}
