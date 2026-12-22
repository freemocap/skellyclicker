import {describe, expect, it} from 'vitest';
import {loadGroupPrefs, prefsKey, saveGroupPrefs} from '../../src/features/labeling/prefs';

function memory() {
  const m = new Map<string, string>();
  return {getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), m};
}

describe('group view prefs', () => {
  it('round-trips per group', () => {
    const s = memory();
    const prefs = {
      layout: 'focus' as const,
      showNames: false,
      showLabels: true,
      adjustments: {brightness: 0.1, contrast: 2, gamma: 1, invert: false},
      activeVideoId: 'v2',
      frames: {v1: 3, v2: 40},
    };
    saveGroupPrefs('g1', prefs, s);
    expect(loadGroupPrefs('g1', s)).toEqual(prefs);
    expect(loadGroupPrefs('g2', s)).toEqual({});
  });

  it('drops malformed values instead of failing', () => {
    const s = memory();
    s.m.set(prefsKey('g'), JSON.stringify({layout: 'mosaic', showNames: 'yes', adjustments: {brightness: 'x', invert: 1}, frames: {a: 1.5, b: 2}}));
    expect(loadGroupPrefs('g', s)).toEqual({adjustments: {brightness: 0, contrast: 1, gamma: 1, invert: false}, frames: {b: 2}});
    s.m.set(prefsKey('g'), '{not json');
    expect(loadGroupPrefs('g', s)).toEqual({});
  });
});
