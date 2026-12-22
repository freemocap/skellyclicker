import {describe, expect, it} from 'vitest';
import type {GroupSummary, Video} from '../../src/api/api';
import {clampFrame, timelineFor} from '../../src/features/labeling/timeline';

function video(id: string, frame_count: number): Video {
  return {video_id: id, group_id: 'g', path: `/v/${id}.mp4`, fingerprint: 'f', width: 64, height: 48, frame_count, fps_nominal: 30, codec: 'h264'};
}

function summary(kind: GroupSummary['group']['kind'], videos: Video[], range: [number, number] | null, offsets = {}): GroupSummary {
  return {
    group: {group_id: 'g', name: 'g', kind, video_ids: videos.map((v) => v.video_id!), sync: {method: 'offsets', offsets}},
    videos,
    removed_videos: [],
    problems: [],
    missing_video_ids: [],
    shared_frame_range: range,
    labeled_frames: 0,
    complete_frames: 0,
  };
}

describe('timelineFor', () => {
  it('maps shared indices through offsets in a synchronized group', () => {
    const t = timelineFor(summary('synchronized', [video('a', 100), video('b', 100)], [0, 98], {b: 2}));
    expect([t.start, t.stop]).toEqual([0, 98]);
    expect(t.frameOf('a', 5)).toBe(5);
    expect(t.frameOf('b', 5)).toBe(7);
    expect(t.frameOf('b', 98)).toBeNull();
  });

  it('uses each video’s own index when unsynchronized', () => {
    const t = timelineFor(summary('unsynchronized', [video('a', 10), video('b', 20)], null));
    expect(t.stop).toBe(20);
    expect(t.frameOf('a', 15)).toBeNull();
    expect(t.frameOf('b', 15)).toBe(15);
  });

  it('clamps to the range', () => {
    const t = timelineFor(summary('single', [video('a', 10)], null));
    expect(clampFrame(t, -3)).toBe(0);
    expect(clampFrame(t, 42)).toBe(9);
    expect(clampFrame(t, 4.6)).toBe(5);
  });
});
