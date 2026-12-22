/** Label edits applied to a moment's views (pure; used for pending edits and the cache). */
import type {MomentView, Observation} from '../../api/api';

export type Edit =
  | {kind: 'put'; observation: Observation}
  | {kind: 'clear'; videoId: string; frameIndex: number; keypointId: string};

/** Apply an edit to a moment's views (in place). */
export function applyEdit(views: Pick<MomentView, 'video_id' | 'frame_index' | 'observations'>[], edit: Edit): void {
  const videoId = edit.kind === 'put' ? edit.observation.video_id : edit.videoId;
  const frameIndex = edit.kind === 'put' ? edit.observation.frame_index : edit.frameIndex;
  const keypointId = edit.kind === 'put' ? edit.observation.keypoint_id : edit.keypointId;
  const view = views.find((v) => v.video_id === videoId && v.frame_index === frameIndex);
  if (!view) return;
  const rest = view.observations.filter((o) => o.keypoint_id !== keypointId);
  view.observations = edit.kind === 'put' ? [...rest, edit.observation] : rest;
}
