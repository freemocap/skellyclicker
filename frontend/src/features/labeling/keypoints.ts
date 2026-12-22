/** Keypoint order, the shared active keypoint, and default colors (04 §Interaction model). */
import type {Keypoint, Skeleton} from '../../api/api';

/** Labelable keypoints in skeleton order (archived ones are hidden from labeling). */
export function labelableKeypoints(skeleton: Skeleton | undefined): Keypoint[] {
  return [...(skeleton?.keypoints ?? [])].filter((k) => !k.archived).sort((a, b) => a.order - b.order);
}

/** The keypoint `delta` steps from `current`, wrapping (as `w`/`s` and auto-advance do in the
 * current app). Falls back to the first keypoint when `current` isn't in the list. */
export function stepKeypoint(keypoints: readonly Keypoint[], current: string | null, delta: number): string | null {
  if (keypoints.length === 0) return null;
  const i = keypoints.findIndex((k) => k.keypoint_id === current);
  if (i < 0) return keypoints[0]!.keypoint_id;
  const n = keypoints.length;
  return keypoints[(((i + delta) % n) + n) % n]!.keypoint_id;
}

/** Default keypoint colors: a color-blind-safe qualitative set (Okabe–Ito, then Tol's
 * "muted"), readable on dark video. A keypoint's own `color` overrides it. */
export const KEYPOINT_PALETTE = [
  '#E69F00', '#56B4E9', '#009E73', '#F0E442', '#0072B2', '#D55E00', '#CC79A7',
  '#88CCEE', '#44AA99', '#DDCC77', '#CC6677', '#AA4499', '#117733', '#999933',
] as const;

export function keypointColor(keypoint: Keypoint, index: number): string {
  return keypoint.color || KEYPOINT_PALETTE[index % KEYPOINT_PALETTE.length]!;
}
