import {describe, expect, it} from 'vitest';
import type {FrameSummary} from '../../src/api/api';
import {filterFrames, framesToCsv, laneStatuses, nextNeedingLabels, queuedPositions, sortFrames} from '../../src/features/labeling/progress';

// Two views; b is offset by +2 (shared i shows a:i, b:i+2), range [0, 10).
const timeline = {
  frameOf: (v: string, i: number) => (v === 'a' ? i : i + 2),
  sharedOf: (v: string, f: number) => (v === 'a' ? f : f - 2),
};
const row = (video_id: string, frame_index: number, status: FrameSummary['status'], extra: Partial<FrameSummary> = {}): FrameSummary => ({
  video_id,
  frame_index,
  status,
  labeled_keypoints: 1,
  origins: ['human'],
  stale: false,
  ...extra,
});
const base = {timeline, start: 0, stop: 10, current: 3, videoIds: ['a', 'b'], frames: [] as FrameSummary[], queue: [] as {video_id: string; frame_index: number}[]};

describe('nextNeedingLabels', () => {
  it('goes to the next queued frame first, wrapping, skipping queued frames already done', () => {
    const queue = [{video_id: 'a', frame_index: 1}, {video_id: 'b', frame_index: 9}, {video_id: 'a', frame_index: 5}];
    const frames = [row('a', 5, 'complete')];
    expect(nextNeedingLabels({...base, queue, frames})).toBe(7); // b:9 is shared 7; a:5 is done
    expect(nextNeedingLabels({...base, current: 8, queue, frames})).toBe(1); // wraps
  });

  it('then frames in progress, then frames nobody has labeled', () => {
    const frames = [row('a', 1, 'in_progress'), row('a', 4, 'complete'), row('b', 6, 'complete'), row('a', 5, 'skipped'), row('b', 7, 'flagged')];
    expect(nextNeedingLabels({...base, frames})).toBe(1);
    const done = frames.filter((f) => f.status !== 'in_progress');
    // 4: a done, b:6 done -> skip. 5: a skipped, b:7 flagged -> skip. 6: a:6 unlabeled.
    expect(nextNeedingLabels({...base, frames: done})).toBe(6);
  });

  it('counts only the given videos (independent: the active one) and returns null when all is done', () => {
    const frames = Array.from({length: 10}, (_, i) => row('a', i, 'complete'));
    expect(nextNeedingLabels({...base, videoIds: ['a'], frames})).toBeNull();
    expect(nextNeedingLabels({...base, frames})).toBe(4); // b has no rows at all
  });
});

describe('lane and queue positions', () => {
  it('shows the worst status per position and maps views through offsets', () => {
    const lane = laneStatuses(timeline, ['a', 'b'], [row('a', 3, 'complete'), row('b', 5, 'flagged'), row('a', 4, 'skipped'), row('c', 1, 'flagged')]);
    expect([...lane.entries()].sort()).toEqual([[3, 'flagged'], [4, 'skipped']]);
    expect([...queuedPositions(timeline, ['b'], [{video_id: 'b', frame_index: 4}, {video_id: 'a', frame_index: 1}])]).toEqual([2]);
  });
});

describe('labeled-frame list', () => {
  const rows = [row('b', 2, 'flagged', {labeled_keypoints: 3}), row('a', 9, 'complete', {labeled_keypoints: 3, note: 'say "hi", ok'}), row('a', 2, 'in_progress')];
  const name = (v: string) => `cam_${v}`;

  it('filters by status and sorts with view/frame tie-breaks', () => {
    expect(filterFrames(rows, {status: 'complete'}).map((r) => r.frame_index)).toEqual([9]);
    expect(sortFrames(rows, 'frame', false, name).map((r) => [r.video_id, r.frame_index])).toEqual([['a', 2], ['b', 2], ['a', 9]]);
    expect(sortFrames(rows, 'keypoints', true, name).map((r) => [r.video_id, r.frame_index])).toEqual([['a', 9], ['b', 2], ['a', 2]]);
    expect(sortFrames(rows, 'status', false, name)[0]!.status).toBe('flagged');
  });

  it('exports CSV with quoting', () => {
    const csv = framesToCsv(rows.slice(1, 2), name, 3).split('\n');
    expect(csv[0]).toBe('video_id,view,frame_index,status,keypoints_labeled,keypoints_total,origins,updated_at,note');
    expect(csv[1]).toBe('a,cam_a,9,complete,3,3,human,,"say ""hi"", ok"');
  });

  it('sorts and filters by reprojection error, and exports it when there is one', () => {
    const withErrors = [
      row('a', 1, 'complete', {reprojection_error_px: 0.4}),
      row('b', 1, 'complete', {reprojection_error_px: 12.5, reprojection_suspect: true}),
      row('c', 1, 'complete'),
    ];
    expect(sortFrames(withErrors, 'error', true, name).map((r) => r.video_id)).toEqual(['b', 'a', 'c']);
    expect(filterFrames(withErrors, {status: 'all', errorOver: 5}).map((r) => r.video_id)).toEqual(['b']);
    expect(filterFrames(withErrors, {status: 'all', errorOver: null})).toHaveLength(3);
    const csv = framesToCsv(withErrors, name, 3).split('\n');
    expect(csv[0]).toMatch(/,note,reprojection_error_px,reprojection_suspect$/);
    expect(csv[2]).toMatch(/,12\.500,yes$/);
    expect(csv[3]).toMatch(/,,$/);
  });
});
