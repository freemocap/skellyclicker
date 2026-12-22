/** Mapping the workspace frame slider to each view's frame index (01 §VideoGroup).
 *
 * Synchronized group: the slider is the shared index `i`; view `v` shows its frame
 * `i + offsets[v]`, over the shared range `[start, stop)` every video covers.
 * Single / unsynchronized: the slider is each video's own frame index; a view past its
 * last frame shows nothing.
 */
import type {GroupSummary} from '../../api/api';

export interface Timeline {
  start: number;
  /** Exclusive. */
  stop: number;
  /** The frame of `videoId` at slider position `i`, or null if that video has none there. */
  frameOf(videoId: string, i: number): number | null;
  /** The slider position showing `videoId`'s frame `frameIndex`, or null if none does. */
  sharedOf(videoId: string, frameIndex: number): number | null;
}

export function timelineFor(summary: GroupSummary): Timeline {
  const {group, videos} = summary;
  const counts = new Map(videos.map((v) => [v.video_id!, v.frame_count]));
  if (group.kind === 'synchronized') {
    const offsets = group.sync?.offsets ?? {};
    const [start, stop] = summary.shared_frame_range ?? [0, 0];
    return {
      start,
      stop,
      frameOf(videoId, i) {
        const f = i + (offsets[videoId] ?? 0);
        const count = counts.get(videoId) ?? 0;
        return f >= 0 && f < count ? f : null;
      },
      sharedOf(videoId, frameIndex) {
        const i = frameIndex - (offsets[videoId] ?? 0);
        return i >= start && i < stop ? i : null;
      },
    };
  }
  const stop = Math.max(0, ...counts.values());
  return {
    start: 0,
    stop,
    frameOf(videoId, i) {
      const count = counts.get(videoId) ?? 0;
      return i >= 0 && i < count ? i : null;
    },
    sharedOf(videoId, frameIndex) {
      const count = counts.get(videoId) ?? 0;
      return frameIndex >= 0 && frameIndex < count ? frameIndex : null;
    },
  };
}

export function clampFrame(timeline: Pick<Timeline, 'start' | 'stop'>, i: number): number {
  if (timeline.stop <= timeline.start) return timeline.start;
  return Math.min(timeline.stop - 1, Math.max(timeline.start, Math.round(i)));
}
