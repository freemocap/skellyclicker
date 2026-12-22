import {describe, expect, it} from 'vitest';
import type {Keypoint} from '../../src/api/api';
import {keypointColor, labelableKeypoints, stepKeypoint} from '../../src/features/labeling/keypoints';

const kp = (id: string, order: number, archived = false): Keypoint => ({keypoint_id: id, name: id, order, archived});

describe('keypoints', () => {
  it('orders by skeleton order and skips archived', () => {
    const list = labelableKeypoints({keypoints: [kp('c', 2), kp('a', 0), kp('old', 1, true), kp('b', 1)]});
    expect(list.map((k) => k.keypoint_id)).toEqual(['a', 'b', 'c']);
  });

  it('steps with wrapping, like the current app', () => {
    const list = [kp('a', 0), kp('b', 1), kp('c', 2)];
    expect(stepKeypoint(list, 'a', 1)).toBe('b');
    expect(stepKeypoint(list, 'c', 1)).toBe('a');
    expect(stepKeypoint(list, 'a', -1)).toBe('c');
    expect(stepKeypoint(list, 'missing', 1)).toBe('a');
    expect(stepKeypoint([], 'a', 1)).toBeNull();
  });

  it('uses the keypoint color, else the palette', () => {
    expect(keypointColor({...kp('a', 0), color: '#123456'}, 0)).toBe('#123456');
    expect(keypointColor(kp('a', 0), 1)).toBe('#56B4E9');
  });
});
