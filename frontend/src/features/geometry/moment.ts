/** Triangulation at the moment on screen (05 §Triangulation & reprojection suggestions), the
 * browser twin of `backend/skellyclicker/geometry/moment.py`: same rules, computed locally so
 * suggestions follow every click without a round trip. Accepting goes through the server,
 * which recomputes from the stored labels.
 *
 * Only independent observations triangulate: origin `human` or `imported`, with a position
 * (visible or occluded). Accepted projections and predictions never do. */
import type {Observation} from '../../api/api';
import {leaveOneOut, projectPoint, triangulate, type Camera, type Vec2, type Vec3} from './camera-geometry';

export interface MomentView {
  /** For views without an observation of the keypoint: where the 3D point projects (stored
   * pixels), if in front of the camera and inside the image. */
  projection: Vec2 | null;
  /** For independent observations: reprojection error (px). */
  error: number | null;
  /** With ≥ 3 independent views: error against the others' point, and the others' agreement. */
  loo: number | null;
  others: number | null;
  /** Likely the wrong view: removing it leaves the rest agreeing within the threshold. */
  suspect: boolean;
}

export interface MomentKeypoint {
  point: Vec3 | null;
  independentViews: number;
  views: ReadonlyMap<string, MomentView>;
}

export const isIndependent = (o: Pick<Observation, 'origin' | 'visibility' | 'x' | 'y'>): boolean =>
  ((o.origin ?? 'human') === 'human' || o.origin === 'imported') && (o.visibility === 'visible' || o.visibility === 'occluded') && o.x != null && o.y != null;

/** `views`: each calibrated view on screen with its camera and its observations at this moment
 * (only views whose image and labels are both for this moment). */
export function momentGeometry(
  views: readonly {videoId: string; camera: Camera; observations: readonly Observation[]}[],
  keypointIds: readonly string[],
  thresholdPx: number,
): Map<string, MomentKeypoint> {
  const out = new Map<string, MomentKeypoint>();
  if (views.length < 2) return out;
  const cameras = views.map((v) => v.camera);
  const byView = views.map((v) => new Map(v.observations.map((o) => [o.keypoint_id, o])));
  for (const kp of keypointIds) {
    const obs = byView.map((m) => m.get(kp));
    const pixels = obs.map((o) => (o && isIndependent(o) ? ([o.x!, o.y!] as const) : null));
    const independentViews = pixels.filter(Boolean).length;
    const tri = triangulate(cameras, pixels);
    const l = tri.point && independentViews >= 3 ? leaveOneOut(cameras, pixels) : null;
    const result = new Map<string, MomentView>();
    views.forEach((v, j) => {
      let projection: Vec2 | null = null;
      if (tri.point && !obs[j]) {
        const p = projectPoint(v.camera, tri.point);
        if (p && p[0] >= -0.5 && p[1] >= -0.5 && p[0] <= v.camera.width - 0.5 && p[1] <= v.camera.height - 0.5) projection = p;
      }
      const independent = pixels[j] !== null;
      result.set(v.videoId, {
        projection,
        error: tri.point && independent ? (tri.errors[j] ?? null) : null,
        loo: independent ? (l?.loo[j] ?? null) : null,
        others: independent ? (l?.others[j] ?? null) : null,
        suspect: false,
      });
    });
    markSuspect(result, thresholdPx);
    out.set(kp, {point: tri.point, independentViews, views: result});
  }
  return out;
}

function markSuspect(views: Map<string, MomentView>, thresholdPx: number): void {
  const all = [...views.values()];
  const worst = Math.max(-Infinity, ...all.map((v) => v.error ?? -Infinity));
  if (!(worst > thresholdPx)) return;
  let best: MomentView | null = null;
  for (const v of all) if (v.others !== null && (best === null || v.others < best.others!)) best = v;
  if (best && best.others! <= thresholdPx) best.suspect = true;
}
