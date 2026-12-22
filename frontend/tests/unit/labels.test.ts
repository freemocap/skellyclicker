import {describe, expect, it} from 'vitest';
import type {Observation} from '../../src/api/api';
import {applyEdit} from '../../src/features/labeling/edits';

const obs = (keypoint_id: string, x: number): Observation => ({video_id: 'v', frame_index: 3, keypoint_id, x, y: 1, visibility: 'visible'});

describe('applyEdit', () => {
  it('places, moves and clears only in the matching view and frame', () => {
    const views = [
      {video_id: 'v', frame_index: 3, observations: [obs('a', 1)]},
      {video_id: 'w', frame_index: 3, observations: []},
    ];
    applyEdit(views, {kind: 'put', observation: obs('b', 2)});
    applyEdit(views, {kind: 'put', observation: obs('a', 5)});
    expect(views[0]!.observations.map((o) => [o.keypoint_id, o.x])).toEqual([['b', 2], ['a', 5]]);
    applyEdit(views, {kind: 'clear', videoId: 'v', frameIndex: 3, keypointId: 'b'});
    expect(views[0]!.observations.map((o) => o.keypoint_id)).toEqual(['a']);
    applyEdit(views, {kind: 'put', observation: {...obs('c', 1), frame_index: 4}}); // another frame: ignored
    applyEdit(views, {kind: 'clear', videoId: 'w', frameIndex: 3, keypointId: 'a'});
    expect(views[0]!.observations).toHaveLength(1);
    expect(views[1]!.observations).toHaveLength(0);
  });
});
