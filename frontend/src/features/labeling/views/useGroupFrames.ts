/** Loads one moment across a group's views (04 §Open questions, decided): wait for every view,
 * up to 150 ms; then show the views that are ready and mark the rest as loading. Labeling
 * is allowed only once every shown frame is confirmed to be the requested one. */
import {useEffect, useRef, useState} from 'react';
import {loadFrame, type LoadedFrame} from './frameCache';

export const WAIT_ALL_MS = 150;

export interface ViewRequest {
  videoId: string;
  /** Null: this view has no frame at this moment (e.g. past its end). */
  frame: number | null;
  /** Index version; the request waits until it is known. */
  version: string | undefined;
}

export interface GroupFrames {
  frames: Record<string, LoadedFrame | null>;
  loading: Record<string, boolean>;
  errors: Record<string, string>;
  /** Every view shows exactly the requested frame (or has none): safe to label. */
  confirmed: boolean;
}

export function confirmedFor(requests: readonly ViewRequest[], frames: Record<string, LoadedFrame | null>): boolean {
  return requests.every((r) => {
    const shown = frames[r.videoId];
    return r.frame === null ? !shown : !!shown && shown.videoId === r.videoId && shown.frameIndex === r.frame;
  });
}

export function useGroupFrames(requests: readonly ViewRequest[]): GroupFrames {
  const [frames, setFrames] = useState<Record<string, LoadedFrame | null>>({});
  const [loading, setLoading] = useState<Record<string, boolean>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const generation = useRef(0);
  const signature = requests.map((r) => `${r.videoId}@${r.frame}@${r.version ?? ''}`).join('|');

  useEffect(() => {
    const gen = ++generation.current;
    const current = () => generation.current === gen;
    const ready: Record<string, LoadedFrame | null> = {};
    const failed: Record<string, string> = {};
    let released = false;
    let outstanding = 0;

    const commit = (ids: string[]) => {
      setFrames((f) => ({...f, ...Object.fromEntries(ids.filter((id) => id in ready).map((id) => [id, ready[id]!]))}));
      setErrors((e) => {
        const next = {...e};
        for (const id of ids) {
          if (id in failed) next[id] = failed[id]!;
          else delete next[id];
        }
        return next;
      });
      setLoading((l) => ({...l, ...Object.fromEntries(ids.map((id) => [id, !(id in ready) && !(id in failed)]))}));
    };
    const all = requests.map((r) => r.videoId);

    for (const r of requests) {
      if (r.frame === null) {
        ready[r.videoId] = null;
        continue;
      }
      if (!r.version) continue; // index version not known yet; counts as outstanding below
      outstanding++;
      loadFrame(r.videoId, r.frame, r.version).then(
        (f) => {
          if (!current()) return;
          ready[r.videoId] = f;
          if (--outstanding === 0 || released) commit(released ? [r.videoId] : all);
        },
        (error: unknown) => {
          if (!current()) return;
          failed[r.videoId] = error instanceof Error ? error.message : String(error);
          if (--outstanding === 0 || released) commit(released ? [r.videoId] : all);
        },
      );
    }
    const waitingForVersion = requests.some((r) => r.frame !== null && !r.version);
    if (outstanding === 0 && !waitingForVersion) {
      commit(all);
      return;
    }
    const timer = window.setTimeout(() => {
      if (!current()) return;
      released = true;
      commit(all);
    }, WAIT_ALL_MS);
    return () => window.clearTimeout(timer);
    // `signature` captures everything about `requests` that matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature]);

  return {frames, loading, errors, confirmed: confirmedFor(requests, frames)};
}
