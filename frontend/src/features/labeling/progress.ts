/** Labeling progress (04 §Labeling progress), as pure functions: the next frame that needs
 * labels (`Enter`), the labeled-frame list's filter, sort and CSV export, and the status of
 * each slider position for the timeline lane. */
import type {FrameSummary, QueueEntry} from '../../api/api';
import type {Timeline} from './timeline';

export type FrameStatus = FrameSummary['status'];

const key = (videoId: string, frameIndex: number) => `${videoId}:${frameIndex}`;

export interface NextInput {
  timeline: Pick<Timeline, 'frameOf' | 'sharedOf'>;
  /** Slider range [start, stop). */
  start: number;
  stop: number;
  /** Current slider position. */
  current: number;
  /** Videos that count (all of a synchronized group; the active one when independent). */
  videoIds: readonly string[];
  frames: readonly Pick<FrameSummary, 'video_id' | 'frame_index' | 'status'>[];
  queue: readonly Pick<QueueEntry, 'video_id' | 'frame_index'>[];
}

/** The next slider position (after `current`, wrapping) that still needs labels: first a
 * queued one, then one in progress, then one never labeled (04 §Interaction model). A view
 * needs labels if it has no status yet or is in progress; complete, skipped and flagged
 * frames are done for now. Null if nothing needs labels. */
export function nextNeedingLabels(input: NextInput): number | null {
  const {timeline, start, stop, current, videoIds, frames, queue} = input;
  if (stop <= start) return null;
  const counted = new Set(videoIds);
  const status = new Map<string, FrameStatus>();
  for (const f of frames) if (counted.has(f.video_id)) status.set(key(f.video_id, f.frame_index), f.status);
  const needs = (videoId: string, frameIndex: number) => {
    const s = status.get(key(videoId, frameIndex));
    return s === undefined || s === 'in_progress';
  };
  /** The first of `positions` after `current`, wrapping around. */
  const nextOf = (positions: Iterable<number>): number | null => {
    let after: number | null = null;
    let first: number | null = null;
    for (const p of positions) {
      if (p < start || p >= stop) continue;
      if (p > current && (after === null || p < after)) after = p;
      if (first === null || p < first) first = p;
    }
    return after ?? (first !== null && first !== current ? first : null);
  };
  const positionsOf = (list: readonly Pick<FrameSummary, 'video_id' | 'frame_index'>[]) =>
    list.flatMap((f) => {
      if (!counted.has(f.video_id) || !needs(f.video_id, f.frame_index)) return [];
      const p = timeline.sharedOf(f.video_id, f.frame_index);
      return p === null ? [] : [p];
    });

  const queued = nextOf(positionsOf(queue));
  if (queued !== null) return queued;
  const inProgress = nextOf(positionsOf(frames.filter((f) => f.status === 'in_progress')));
  if (inProgress !== null) return inProgress;
  // Never labeled: some view there has a frame and no status row.
  const n = stop - start;
  for (let k = 1; k < n; k++) {
    const p = start + ((current - start + k) % n);
    for (const v of videoIds) {
      const f = timeline.frameOf(v, p);
      if (f !== null && !status.has(key(v, f))) return p;
    }
  }
  return null;
}

/** Status shown for each slider position in the timeline lane, worst first: flagged, in
 * progress, complete, skipped. Positions with no labeled view are absent. */
export const LANE_ORDER: readonly FrameStatus[] = ['flagged', 'in_progress', 'complete', 'skipped'];

export function laneStatuses(
  timeline: Pick<Timeline, 'sharedOf'>,
  videoIds: readonly string[],
  frames: readonly Pick<FrameSummary, 'video_id' | 'frame_index' | 'status'>[],
): Map<number, FrameStatus> {
  const counted = new Set(videoIds);
  const out = new Map<number, FrameStatus>();
  for (const f of frames) {
    if (!counted.has(f.video_id)) continue;
    const p = timeline.sharedOf(f.video_id, f.frame_index);
    if (p === null) continue;
    const prev = out.get(p);
    if (prev === undefined || LANE_ORDER.indexOf(f.status) < LANE_ORDER.indexOf(prev)) out.set(p, f.status);
  }
  return out;
}

export function queuedPositions(
  timeline: Pick<Timeline, 'sharedOf'>,
  videoIds: readonly string[],
  queue: readonly Pick<QueueEntry, 'video_id' | 'frame_index'>[],
): Set<number> {
  const counted = new Set(videoIds);
  const out = new Set<number>();
  for (const q of queue) {
    if (!counted.has(q.video_id)) continue;
    const p = timeline.sharedOf(q.video_id, q.frame_index);
    if (p !== null) out.add(p);
  }
  return out;
}

// -- labeled-frame list --------------------------------------------------------------

export type SortKey = 'view' | 'frame' | 'status' | 'keypoints' | 'origins' | 'error' | 'updated' | 'note';

export interface ListFilter {
  status: FrameStatus | 'all';
  /** Only frames whose largest reprojection error is over this (px). */
  errorOver?: number | null;
}

export function filterFrames<T extends Pick<FrameSummary, 'status' | 'reprojection_error_px'>>(rows: readonly T[], filter: ListFilter): T[] {
  const over = filter.errorOver;
  return rows.filter(
    (r) => (filter.status === 'all' || r.status === filter.status) && (over == null || (r.reprojection_error_px ?? -1) > over),
  );
}

/** Sorted copy; ties fall back to view then frame, so the order is stable. */
export function sortFrames<T extends FrameSummary>(
  rows: readonly T[],
  by: SortKey,
  descending: boolean,
  viewName: (videoId: string) => string,
): T[] {
  const value = (r: T): string | number => {
    switch (by) {
      case 'view':
        return viewName(r.video_id);
      case 'frame':
        return r.frame_index;
      case 'status':
        return LANE_ORDER.indexOf(r.status);
      case 'keypoints':
        return r.labeled_keypoints;
      case 'origins':
        return r.origins.join(',');
      case 'error':
        return r.reprojection_error_px ?? -1;
      case 'updated':
        return r.updated_at ?? '';
      case 'note':
        return r.note ?? '';
    }
  };
  const compare = (a: string | number, b: string | number) =>
    typeof a === 'number' && typeof b === 'number' ? a - b : String(a).localeCompare(String(b));
  return [...rows].sort((a, b) => {
    const primary = compare(value(a), value(b)) * (descending ? -1 : 1);
    return primary || compare(viewName(a.video_id), viewName(b.video_id)) || a.frame_index - b.frame_index;
  });
}

function csvCell(v: string | number): string {
  const s = String(v);
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/** The list as CSV (what the table shows, in its order). */
export function framesToCsv(rows: readonly FrameSummary[], viewName: (videoId: string) => string, keypointCount: number): string {
  // The error column only for calibrated groups, so other lists keep their columns.
  const errors = rows.some((r) => r.reprojection_error_px != null);
  const header = ['video_id', 'view', 'frame_index', 'status', 'keypoints_labeled', 'keypoints_total', 'origins', 'updated_at', 'note'];
  if (errors) header.push('reprojection_error_px', 'reprojection_suspect');
  const lines = rows.map((r) =>
    [
      r.video_id,
      viewName(r.video_id),
      r.frame_index,
      r.stale ? 'complete (skeleton changed)' : r.status,
      r.labeled_keypoints,
      keypointCount,
      r.origins.join(' '),
      r.updated_at ?? '',
      r.note ?? '',
      ...(errors ? [r.reprojection_error_px?.toFixed(3) ?? '', r.reprojection_suspect ? 'yes' : ''] : []),
    ]
      .map(csvCell)
      .join(','),
  );
  return [header.join(','), ...lines].join('\n') + '\n';
}
