import {describe, expect, it} from 'vitest';
import {recordingName, suggestGroupName, uniqueName} from '../../src/features/groups/groupName';

describe('group names', () => {
  it('uses the shared folder of the videos', () => {
    expect(recordingName(['/data/mouse_03/cam0.mp4', '/data/mouse_03/cam1.mp4'])).toBe('mouse_03');
    expect(recordingName(['/data/mouse_03/top/a.mp4', '/data/mouse_03/side/b.mp4'])).toBe('mouse_03');
  });

  it('skips generic video folders (FreeMoCap layout)', () => {
    expect(recordingName(['/rec/session_2024/synchronized_videos/c0.mp4', '/rec/session_2024/synchronized_videos/c1.mp4'])).toBe('session_2024');
  });

  it('handles Windows paths and roots', () => {
    expect(recordingName(['C:\\data\\trial1\\a.mp4'])).toBe('trial1');
    expect(recordingName(['C:\\a.mp4'])).toBeNull();
    expect(recordingName(['/a.mp4', '/b.mp4'])).toBeNull();
    expect(recordingName([])).toBeNull();
  });

  it('avoids existing names', () => {
    expect(uniqueName('x', new Set(['x', 'x (2)']))).toBe('x (3)');
    expect(suggestGroupName([], new Set(['Group 1']))).toBe('Group 2');
    expect(suggestGroupName(['/d/s1/a.mp4'], new Set(['s1']))).toBe('s1 (2)');
  });
});
