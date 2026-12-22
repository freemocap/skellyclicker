/** The browser's moment geometry: projections, errors and the suspect view (05). */
import {describe, expect, it} from 'vitest';
import type {Observation} from '../../src/api/api';
import {cameraFromModel, projectPoint, type Vec3} from '../../src/features/geometry/camera-geometry';
import {momentGeometry} from '../../src/features/geometry/moment';
import vectors from './geometry_test_vectors.json';

const cams = ['cam_0', 'cam_1', 'cam_2'].map((id) => cameraFromModel(vectors.cameras.find((c) => c.camera_id === id)!));
const point: Vec3 = [40, -30, 220];
const truth = cams.map((c) => projectPoint(c, point)!);

const obs = (videoId: string, x: number, y: number, origin: Observation['origin'] = 'human'): Observation => ({
  video_id: videoId,
  frame_index: 5,
  keypoint_id: 'nose',
  x,
  y,
  visibility: 'visible',
  origin,
  source_ref: null,
});
const views = (observations: (Observation | null)[]) =>
  cams.map((camera, i) => ({videoId: `v${i}`, camera, observations: observations[i] ? [observations[i]!] : []}));

describe('momentGeometry', () => {
  it('projects two clicks into the third view', () => {
    const m = momentGeometry(views([obs('v0', ...truth[0]!), obs('v1', ...truth[1]!), null]), ['nose', 'ear'], 5).get('nose')!;
    expect(m.independentViews).toBe(2);
    const p = m.views.get('v2')!.projection!;
    expect(Math.hypot(p[0] - truth[2]![0], p[1] - truth[2]![1])).toBeLessThan(1e-6);
    expect(m.views.get('v0')!.error!).toBeLessThan(1e-6);
    expect(m.views.get('v0')!.projection).toBeNull();
  });

  it('accepted projections and predictions do not triangulate, and get no suggestion', () => {
    const m = momentGeometry(
      views([obs('v0', ...truth[0]!), obs('v1', ...truth[1]!, 'accepted_prediction'), obs('v2', ...truth[2]!, 'accepted_projection')]),
      ['nose'],
      5,
    ).get('nose')!;
    expect(m.point).toBeNull();
    expect([...m.views.values()].every((v) => v.projection === null)).toBe(true);
  });

  it('marks the view that disagrees', () => {
    const m = momentGeometry(views([obs('v0', ...truth[0]!), obs('v1', ...truth[1]!), obs('v2', truth[2]![0] + 14, truth[2]![1] - 14)]), ['nose'], 5).get('nose')!;
    expect([...m.views.entries()].filter(([, v]) => v.suspect).map(([id]) => id)).toEqual(['v2']);
    const fine = momentGeometry(views([obs('v0', ...truth[0]!), obs('v1', ...truth[1]!), obs('v2', ...truth[2]!)]), ['nose'], 5).get('nose')!;
    expect([...fine.views.values()].some((v) => v.suspect)).toBe(false);
  });
});
