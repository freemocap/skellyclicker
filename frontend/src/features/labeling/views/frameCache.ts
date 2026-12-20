/** Frames for the labeling views: fetched from the frame server, identity-checked, decoded to
 * ImageBitmap (off the main thread), and kept in a small LRU (04 §Rendering stack, 02). */
import {backendOrigin} from '../../../app/backend';

export interface LoadedFrame {
  videoId: string;
  frameIndex: number;
  bitmap: ImageBitmap;
  /** Source size (stored coordinates); the bitmap may be smaller when downscaled. */
  srcWidth: number;
  srcHeight: number;
  indexVersion: string;
}

/** The server answered with a different frame than requested: never label on it. */
export class FrameIdentityError extends Error {}

// A 1080p bitmap is ~8 MB. Evicted bitmaps are left to garbage collection rather than
// closed: a view may still hold one (and re-upload it after remounting).
const CAPACITY = 48;
const cache = new Map<string, Promise<LoadedFrame>>();

function key(videoId: string, frameIndex: number, version: string): string {
  return `${videoId}:${frameIndex}:${version}`;
}

async function fetchFrame(videoId: string, frameIndex: number, version: string): Promise<LoadedFrame> {
  const url = `${backendOrigin()}/api/videos/${encodeURIComponent(videoId)}/frames/${frameIndex}?v=${encodeURIComponent(version)}`;
  const response = await fetch(url);
  if (!response.ok) throw new Error(`frame ${frameIndex} of ${videoId}: HTTP ${response.status}`);
  const served = Number(response.headers.get('X-Frame-Index'));
  if (served !== frameIndex) {
    throw new FrameIdentityError(`asked for frame ${frameIndex} of ${videoId}, got ${served}`);
  }
  const bitmap = await createImageBitmap(await response.blob(), {
    colorSpaceConversion: 'none',
    premultiplyAlpha: 'none',
  });
  return {
    videoId,
    frameIndex,
    bitmap,
    srcWidth: Number(response.headers.get('X-Source-Width')) || bitmap.width,
    srcHeight: Number(response.headers.get('X-Source-Height')) || bitmap.height,
    indexVersion: response.headers.get('X-Index-Version') ?? version,
  };
}

/** The frame, from cache or the server. Failed loads aren't cached. */
export function loadFrame(videoId: string, frameIndex: number, version: string): Promise<LoadedFrame> {
  const k = key(videoId, frameIndex, version);
  const hit = cache.get(k);
  if (hit) {
    cache.delete(k); // refresh LRU position
    cache.set(k, hit);
    return hit;
  }
  const promise = fetchFrame(videoId, frameIndex, version);
  cache.set(k, promise);
  promise.catch(() => cache.get(k) === promise && cache.delete(k));
  while (cache.size > CAPACITY) {
    const oldest = cache.keys().next().value!;
    cache.delete(oldest);
  }
  return promise;
}

/** Warm the cache for frames the user is likely to step to next. */
export function prefetchFrames(videoId: string, frames: number[], version: string): void {
  for (const f of frames) {
    if (f >= 0 && !cache.has(key(videoId, f, version))) void loadFrame(videoId, f, version).catch(() => undefined);
  }
}
