/** The browser geometry against the backend's shared vectors (05 §Shared implementation). */
import {describe, expect, it} from 'vitest';
import {
  cameraFromModel,
  depthRange,
  leaveOneOut,
  epipolarPolylines,
  pixelRay,
  projectPoint,
  triangulate,
  undistortPixel,
  validRadius,
  type Camera,
  type Vec2,
  type Vec3,
} from '../../src/features/geometry/camera-geometry';
import vectors from './geometry_test_vectors.json';

type Nullable<T> = T | null;
const TOL = vectors.tolerance_px;
const cameras = new Map<string, Camera>(vectors.cameras.map((c) => [c.camera_id, cameraFromModel(c)]));
const cam = (id: string) => cameras.get(id)!;

function close(actual: readonly number[] | null, expected: readonly number[] | null, tol = TOL) {
  if (expected === null) {
    expect(actual).toBeNull();
    return;
  }
  expect(actual).not.toBeNull();
  expected.forEach((v, i) => expect(Math.abs(actual![i]! - v)).toBeLessThan(tol * Math.max(1, Math.abs(v))));
}

describe('camera-geometry matches the backend', () => {
  it('projects points (null behind the camera)', () => {
    for (const c of vectors.project) {
      c.points.forEach((p, i) => close(projectPoint(cam(c.camera), p as unknown as Vec3), c.pixels[i] as Nullable<number[]>));
    }
  });

  it('undistorts pixels', () => {
    for (const c of vectors.undistort) {
      c.pixels.forEach((p, i) => close(undistortPixel(cam(c.camera), p as unknown as Vec2), c.normalized[i]!, 1e-9));
    }
  });

  it('finds the same valid radius and depth range', () => {
    for (const [id, r] of Object.entries(vectors.valid_radius)) expect(Math.abs(validRadius(cam(id)) - r)).toBeLessThan(1e-9);
    const range = depthRange(vectors.depth_range.cameras.map(cam));
    expect(range.near).toBeCloseTo(vectors.depth_range.near, 9);
    expect(range.far).toBeCloseTo(vectors.depth_range.far, 6);
  });

  it('triangulates (with missing views, noise and a rescaled camera)', () => {
    for (const c of vectors.triangulate) {
      const group = c.cameras.map(cam);
      c.pixels.forEach((views, i) => {
        const result = triangulate(group, views as Nullable<Vec2>[]);
        close(result.point, c.points[i] as Nullable<number[]>);
        const l = leaveOneOut(group, views as Nullable<Vec2>[]);
        c.loo[i]!.forEach((e, j) => (e === null ? expect(l.loo[j]).toBeNull() : expect(Math.abs(l.loo[j]! - e)).toBeLessThan(TOL)));
        c.others[i]!.forEach((e, j) => (e === null ? expect(l.others[j]).toBeNull() : expect(Math.abs(l.others[j]! - e)).toBeLessThan(TOL)));
        c.errors[i]!.forEach((e, j) => (e === null ? expect(result.errors[j]).toBeNull() : expect(Math.abs(result.errors[j]! - e)).toBeLessThan(TOL)));
      });
    }
  });

  it('draws the same epipolar curves', () => {
    for (const c of vectors.epipolar) {
      const ray = pixelRay(cam(c.source), c.pixel as unknown as Vec2);
      close(ray.origin, c.origin);
      close(ray.direction, c.direction, 1e-12);
      const lines = epipolarPolylines(cam(c.target), ray, c.near, c.far, c.samples);
      expect(lines.map((l) => l.length)).toEqual(c.lines.map((l) => l.length));
      lines.forEach((line, i) => line.forEach((p, j) => close(p, c.lines[i]![j]!)));
    }
  });
});

describe('geometry behaviour', () => {
  it('an epipolar curve passes through the matching pixel', () => {
    const [a, b] = [cam('cam_0'), cam('cam_1')];
    const point: Vec3 = [40, -60, 250];
    const pa = projectPoint(a, point)!;
    const pb = projectPoint(b, point)!;
    const {near, far} = depthRange([a, b]);
    const lines = epipolarPolylines(b, pixelRay(a, pa), near, far, 2048);
    let best = Infinity;
    for (const line of lines) {
      for (let i = 1; i < line.length; i += 1) {
        const p = line[i - 1]!;
        const q = line[i]!;
        const vx = q[0] - p[0];
        const vy = q[1] - p[1];
        const t = Math.max(0, Math.min(1, ((pb[0] - p[0]) * vx + (pb[1] - p[1]) * vy) / (vx * vx + vy * vy)));
        best = Math.min(best, Math.hypot(p[0] + t * vx - pb[0], p[1] + t * vy - pb[1]));
      }
    }
    expect(best).toBeLessThan(0.5);
  });

  it('barrel distortion cannot fold a ray back across the image', () => {
    const portrait = cam('portrait');
    const ray = {origin: portrait.center, direction: [0, 0, 1] as Vec3};
    // A ray far off to the side must not come back in at the opposite edge.
    const side = {origin: [portrait.center[0] + 5000, portrait.center[1], portrait.center[2]] as Vec3, direction: ray.direction};
    const {near, far} = depthRange([cam('cam_0'), cam('cam_1')]);
    for (const line of epipolarPolylines(portrait, side, near, far, 256)) {
      for (const [x, y] of line) expect(Math.hypot(...undistortPixel(portrait, [x, y]))).toBeLessThanOrEqual(validRadius(portrait) + 1e-6);
    }
  });

  it('needs two views', () => {
    const r = triangulate([cam('cam_0'), cam('cam_1')], [[600, 300], null]);
    expect(r.point).toBeNull();
    expect(r.errors).toEqual([null, null]);
  });
});
