/** Camera geometry in the browser (05 §Shared implementation), ported from sfn26's
 * `labeling/camera-geometry.ts` and extended to OpenCV's full pinhole model (k3 and the
 * rational k4–k6). It follows `backend/skellyclicker/geometry/` formula for formula; the shared
 * vectors (`tests/unit/geometry_test_vectors.json`) hold both to 1e-6 px.
 *
 * Pixels are OpenCV's, centers at integers: the same as stored label coordinates (README §4).
 * `R`, `t` map world to camera; the camera looks down +z. */

export type Vec2 = readonly [number, number];
export type Vec3 = readonly [number, number, number];
export type Mat3 = readonly [Vec3, Vec3, Vec3];
type Vec4 = readonly [number, number, number, number];

/** A camera as the API sends it (`CalibrationView.camera`: already at the video's size). */
export interface CameraModelData {
  camera_id: string;
  image_size: readonly [number, number] | readonly number[];
  K: readonly (readonly number[])[];
  dist: readonly number[];
  R: readonly (readonly number[])[];
  t: readonly number[];
}

export interface Camera {
  readonly id: string;
  readonly width: number;
  readonly height: number;
  readonly fx: number;
  readonly fy: number;
  readonly cx: number;
  readonly cy: number;
  /** k1, k2, p1, p2, k3, k4, k5, k6 (missing ones 0). */
  readonly dist: readonly [number, number, number, number, number, number, number, number];
  readonly R: Mat3;
  readonly t: Vec3;
  /** Camera center in world coordinates: -Rᵀt. */
  readonly center: Vec3;
}

export interface Ray {
  readonly origin: Vec3;
  /** Unit direction in world coordinates. */
  readonly direction: Vec3;
}

export interface Triangulation {
  /** Null when fewer than two views, no finite solution, or behind an observing camera. */
  readonly point: Vec3 | null;
  /** Reprojection error (px) per view, null where the view has no pixel (or no point). */
  readonly errors: readonly (number | null)[];
}

/** Matches the backend (camera.py). */
const UNDISTORT_MAX_ITERATIONS = 100;
const UNDISTORT_TOLERANCE = 1e-14;
const MIN_DEPTH = 1e-9;
/** valid_radius scan (epipolar.py). */
const TURNING_STEP = 0.002;
const TURNING_STEPS = 2000;
export const DEFAULT_EPIPOLAR_SAMPLES = 256;

const vec3 = (v: readonly number[] | undefined): Vec3 => {
  if (!v || v.length !== 3) throw new Error('expected 3 values');
  return [v[0]!, v[1]!, v[2]!];
};
const mat3 = (m: readonly (readonly number[])[]): Mat3 => {
  if (m.length !== 3) throw new Error('expected a 3x3 matrix');
  return [vec3(m[0]), vec3(m[1]), vec3(m[2])];
};
const mul = (m: Mat3, v: Vec3): Vec3 => [
  m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
  m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
  m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
];
const mulT = (m: Mat3, v: Vec3): Vec3 => [
  m[0][0] * v[0] + m[1][0] * v[1] + m[2][0] * v[2],
  m[0][1] * v[0] + m[1][1] * v[1] + m[2][1] * v[2],
  m[0][2] * v[0] + m[1][2] * v[1] + m[2][2] * v[2],
];
const add = (a: Vec3, b: Vec3): Vec3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const scale = (v: Vec3, s: number): Vec3 => [v[0] * s, v[1] * s, v[2] * s];
const norm3 = (v: Vec3): number => Math.hypot(v[0], v[1], v[2]);
export const distance = (a: Vec3, b: Vec3): number => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

export function cameraFromModel(model: CameraModelData): Camera {
  const K = mat3(model.K);
  const R = mat3(model.R);
  const t = vec3(model.t);
  if (![4, 5, 8].includes(model.dist.length)) throw new Error(`camera ${model.camera_id}: 4, 5 or 8 distortion coefficients`);
  const d = [0, 0, 0, 0, 0, 0, 0, 0];
  model.dist.forEach((v, i) => (d[i] = v));
  const width = model.image_size[0]!;
  const height = model.image_size[1]!;
  return {
    id: model.camera_id,
    width,
    height,
    fx: K[0][0],
    fy: K[1][1],
    cx: K[0][2],
    cy: K[1][2],
    dist: d as unknown as Camera['dist'],
    R,
    t,
    center: scale(mulT(R, t), -1),
  };
}

export const toCamera = (camera: Camera, point: Vec3): Vec3 => add(mul(camera.R, point), camera.t);

/** Undistorted normalized coordinates → pixel. */
export function distort(camera: Camera, x: number, y: number): Vec2 {
  const [k1, k2, p1, p2, k3, k4, k5, k6] = camera.dist;
  const r2 = x * x + y * y;
  const radial = (1 + r2 * (k1 + r2 * (k2 + r2 * k3))) / (1 + r2 * (k4 + r2 * (k5 + r2 * k6)));
  const xd = x * radial + 2 * p1 * x * y + p2 * (r2 + 2 * x * x);
  const yd = y * radial + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y;
  return [camera.fx * xd + camera.cx, camera.fy * yd + camera.cy];
}

/** World point → pixel; null at or behind the camera plane. */
export function projectPoint(camera: Camera, point: Vec3): Vec2 | null {
  const local = toCamera(camera, point);
  if (!(local[2] > MIN_DEPTH)) return null;
  return distort(camera, local[0] / local[2], local[1] / local[2]);
}

/** Pixel → undistorted normalized coordinates (OpenCV's fixed-point iteration, to convergence). */
export function undistortPixel(camera: Camera, pixel: Vec2): Vec2 {
  const [k1, k2, p1, p2, k3, k4, k5, k6] = camera.dist;
  const yd = (pixel[1] - camera.cy) / camera.fy;
  const xd = (pixel[0] - camera.cx) / camera.fx;
  let x = xd;
  let y = yd;
  for (let i = 0; i < UNDISTORT_MAX_ITERATIONS; i += 1) {
    const r2 = x * x + y * y;
    const icdist = (1 + r2 * (k4 + r2 * (k5 + r2 * k6))) / (1 + r2 * (k1 + r2 * (k2 + r2 * k3)));
    const dx = 2 * p1 * x * y + p2 * (r2 + 2 * x * x);
    const dy = p1 * (r2 + 2 * y * y) + 2 * p2 * x * y;
    const nx = (xd - dx) * icdist;
    const ny = (yd - dy) * icdist;
    const change = Math.max(Math.abs(nx - x), Math.abs(ny - y));
    x = nx;
    y = ny;
    if (change < UNDISTORT_TOLERANCE) break;
  }
  return [x, y];
}

/** The world ray through a pixel. */
export function pixelRay(camera: Camera, pixel: Vec2): Ray {
  const [x, y] = undistortPixel(camera, pixel);
  const d = mulT(camera.R, [x, y, 1]);
  return {origin: camera.center, direction: scale(d, 1 / norm3(d))};
}

function distortedRadius(camera: Camera, r: number): number {
  const [k1, k2, , , k3, k4, k5, k6] = camera.dist;
  const r2 = r * r;
  return (r * (1 + r2 * (k1 + r2 * (k2 + r2 * k3)))) / (1 + r2 * (k4 + r2 * (k5 + r2 * k6)));
}

/** Largest undistorted normalized radius to draw at: where radial distortion stops growing
 * (beyond it rays fold back into the image), and at most 1.2× the image corners' radius. */
const radiusCache = new WeakMap<Camera, number>();

export function validRadius(camera: Camera): number {
  const cached = radiusCache.get(camera);
  if (cached !== undefined) return cached;
  const r = computeValidRadius(camera);
  radiusCache.set(camera, r);
  return r;
}

function computeValidRadius(camera: Camera): number {
  let turning = Infinity;
  let prev = 0;
  for (let i = 1; i <= TURNING_STEPS; i += 1) {
    const rd = distortedRadius(camera, i * TURNING_STEP);
    if (!(rd > prev)) {
      turning = (i - 1) * TURNING_STEP;
      break;
    }
    prev = rd;
  }
  const corners: Vec2[] = [[-0.5, -0.5], [camera.width - 0.5, -0.5], [-0.5, camera.height - 0.5], [camera.width - 0.5, camera.height - 0.5]];
  const radii = corners.map((c) => Math.hypot(...undistortPixel(camera, c))).filter(Number.isFinite);
  const cornerLimit = radii.length ? 1.2 * Math.max(...radii) : Infinity;
  return Math.min(turning, cornerLimit);
}

/** Depth range to sample rays over: 1% to 20× the largest distance between camera centers. */
export function depthRange(cameras: readonly Camera[]): {near: number; far: number} {
  let size = 0;
  cameras.forEach((a, i) => cameras.slice(i + 1).forEach((b) => (size = Math.max(size, distance(a.center, b.center)))));
  if (!(size > 0)) size = Math.max(1, ...cameras.map((c) => norm3(c.center))) || 1;
  return {near: 0.01 * size, far: 20 * size};
}

/** The ray's epipolar curve in `target` (pixels), as polylines of ≥ 2 points. The ray is sampled
 * at geometrically spaced depths; samples behind the camera or past `validRadius` split it. */
export function epipolarPolylines(target: Camera, ray: Ray, near: number, far: number, samples = DEFAULT_EPIPOLAR_SAMPLES): Vec2[][] {
  if (!(near > 0 && far > near && samples >= 2)) throw new Error('epipolar sampling needs 0 < near < far and at least two samples');
  const limit = validRadius(target);
  const lines: Vec2[][] = [];
  let current: Vec2[] = [];
  for (let i = 0; i < samples; i += 1) {
    const depth = near * Math.pow(far / near, i / (samples - 1));
    const local = toCamera(target, add(ray.origin, scale(ray.direction, depth)));
    const z = local[2];
    const x = local[0] / z;
    const y = local[1] / z;
    if (z > MIN_DEPTH && Math.hypot(x, y) <= limit) {
      current.push(distort(target, x, y));
    } else {
      if (current.length >= 2) lines.push(current);
      current = [];
    }
  }
  if (current.length >= 2) lines.push(current);
  return lines;
}

/** Eigenvector of the smallest eigenvalue of a symmetric 4x4 matrix (row-major, 16 values),
 * by cyclic Jacobi rotations. */
function smallestEigenvector(input: readonly number[]): Vec4 {
  const a = Float64Array.from(input);
  const v = Float64Array.from([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
  const at = (m: Float64Array, r: number, c: number) => m[r * 4 + c]!;
  const put = (m: Float64Array, r: number, c: number, x: number) => void (m[r * 4 + c] = x);
  for (let sweep = 0; sweep < 100; sweep += 1) {
    let off = 0;
    let diag = 0;
    for (let p = 0; p < 4; p += 1) {
      diag += at(a, p, p) ** 2;
      for (let q = p + 1; q < 4; q += 1) off += at(a, p, q) ** 2;
    }
    if (off <= 1e-30 * diag) break;
    for (let p = 0; p < 4; p += 1) {
      for (let q = p + 1; q < 4; q += 1) {
        const apq = at(a, p, q);
        if (apq === 0) continue;
        const theta = (at(a, q, q) - at(a, p, p)) / (2 * apq);
        const t = Math.sign(theta || 1) / (Math.abs(theta) + Math.sqrt(theta * theta + 1));
        const c = 1 / Math.sqrt(t * t + 1);
        const s = t * c;
        for (let k = 0; k < 4; k += 1) {
          const akp = at(a, k, p);
          const akq = at(a, k, q);
          put(a, k, p, c * akp - s * akq);
          put(a, k, q, s * akp + c * akq);
        }
        for (let k = 0; k < 4; k += 1) {
          const apk = at(a, p, k);
          const aqk = at(a, q, k);
          put(a, p, k, c * apk - s * aqk);
          put(a, q, k, s * apk + c * aqk);
        }
        for (let k = 0; k < 4; k += 1) {
          const vkp = at(v, k, p);
          const vkq = at(v, k, q);
          put(v, k, p, c * vkp - s * vkq);
          put(v, k, q, s * vkp + c * vkq);
        }
      }
    }
  }
  let smallest = 0;
  for (let i = 1; i < 4; i += 1) if (at(a, i, i) < at(a, smallest, smallest)) smallest = i;
  return [at(v, 0, smallest), at(v, 1, smallest), at(v, 2, smallest), at(v, 3, smallest)];
}

/** DLT in undistorted normalized coordinates (triangulate.py): `pixels[i]` is view i's pixel or
 * null. Translations are scaled by the rig's mean |t| to keep the system well conditioned. */
export function triangulate(cameras: readonly Camera[], pixels: readonly (Vec2 | null)[]): Triangulation {
  if (cameras.length !== pixels.length) throw new Error(`${pixels.length} pixels for ${cameras.length} cameras`);
  const none: Triangulation = {point: null, errors: pixels.map(() => null)};
  const views = cameras.flatMap((camera, i) => {
    const pixel = pixels[i];
    return pixel ? [{camera, pixel}] : [];
  });
  if (views.length < 2) return none;
  const s = Math.max(cameras.reduce((sum, c) => sum + norm3(c.t), 0) / cameras.length, 1e-12);
  const ata = new Array<number>(16).fill(0);
  for (const {camera, pixel} of views) {
    const [x, y] = undistortPixel(camera, pixel);
    const [r0, r1, r2] = camera.R;
    const p0: Vec4 = [r0[0], r0[1], r0[2], camera.t[0] / s];
    const p1: Vec4 = [r1[0], r1[1], r1[2], camera.t[1] / s];
    const p2: Vec4 = [r2[0], r2[1], r2[2], camera.t[2] / s];
    for (const [c, p] of [[x, p0], [y, p1]] as const) {
      const row: Vec4 = [c * p2[0] - p[0], c * p2[1] - p[1], c * p2[2] - p[2], c * p2[3] - p[3]];
      for (let r = 0; r < 4; r += 1) for (let k = 0; k < 4; k += 1) ata[r * 4 + k]! += row[r]! * row[k]!;
    }
  }
  const [h0, h1, h2, h3] = smallestEigenvector(ata);
  if (!(Math.abs(h3) > 1e-12 * Math.hypot(h0, h1, h2))) return none;
  const point: Vec3 = [(h0 / h3) * s, (h1 / h3) * s, (h2 / h3) * s];
  if (!point.every(Number.isFinite)) return none;
  const errors: (number | null)[] = [];
  for (let i = 0; i < cameras.length; i += 1) {
    const pixel = pixels[i];
    if (!pixel) {
      errors.push(null);
      continue;
    }
    const projected = projectPoint(cameras[i]!, point);
    if (!projected) return none;
    errors.push(Math.hypot(projected[0] - pixel[0], projected[1] - pixel[1]));
  }
  return {point, errors};
}

export interface LeaveOneOut {
  /** Per view: its error against the point triangulated from the other views. */
  readonly loo: readonly (number | null)[];
  /** Per view: the other views' mean error without it (how well the rest agree). */
  readonly others: readonly (number | null)[];
}

/** Leave each view out in turn (triangulate.py `leave_one_out`); needs ≥ 3 views, else null. */
export function leaveOneOut(cameras: readonly Camera[], pixels: readonly (Vec2 | null)[]): LeaveOneOut {
  const present = pixels.filter(Boolean).length;
  const loo: (number | null)[] = pixels.map(() => null);
  const others: (number | null)[] = pixels.map(() => null);
  if (present < 3) return {loo, others};
  pixels.forEach((pixel, j) => {
    if (!pixel) return;
    const rest = pixels.map((p, i) => (i === j ? null : p));
    const tri = triangulate(cameras, rest);
    if (!tri.point) return;
    const projected = projectPoint(cameras[j]!, tri.point);
    if (!projected) return;
    loo[j] = Math.hypot(projected[0] - pixel[0], projected[1] - pixel[1]);
    const errs = tri.errors.filter((e): e is number => e !== null);
    others[j] = errs.reduce((a, b) => a + b, 0) / errs.length;
  });
  return {loo, others};
}
