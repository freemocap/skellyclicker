import {describe, expect, it} from 'vitest';
import {ACTIONS, chordMap, compactOverrides, effectiveBindings} from '../../src/features/keys/actions';
import {chordFromEvent, findConflicts, formatChord, isReserved, normalizeChord} from '../../src/features/keys/chords';

const key = (code: string, mods: Partial<{shift: boolean; ctrl: boolean; alt: boolean; meta: boolean}> = {}) => ({
  code, shiftKey: !!mods.shift, ctrlKey: !!mods.ctrl, altKey: !!mods.alt, metaKey: !!mods.meta,
});

describe('chords', () => {
  it('builds chords from physical keys, with Mod = Cmd on macOS and Ctrl elsewhere', () => {
    expect(chordFromEvent(key('KeyD'), false)).toBe('KeyD');
    expect(chordFromEvent(key('KeyZ', {meta: true, shift: true}), true)).toBe('Mod+Shift+KeyZ');
    expect(chordFromEvent(key('KeyZ', {ctrl: true}), false)).toBe('Mod+KeyZ');
    expect(chordFromEvent(key('KeyZ', {ctrl: true}), true)).toBe('Ctrl+KeyZ');
    expect(chordFromEvent(key('ShiftLeft', {shift: true}), false)).toBeNull();
  });

  it('normalizes spelling and order', () => {
    expect(normalizeChord('shift+mod+KeyZ')).toBe('Mod+Shift+KeyZ');
    expect(normalizeChord('Hyper+KeyZ')).toBeNull();
    expect(normalizeChord('Shift')).toBeNull();
  });

  it('formats for each platform and keyboard layout', () => {
    expect(formatChord('Mod+Shift+KeyZ', true)).toBe('⌘⇧Z');
    expect(formatChord('Mod+Shift+KeyZ', false)).toBe('Ctrl+Shift+Z');
    expect(formatChord('Comma', false)).toBe(',');
    expect(formatChord('KeyQ', false, new Map([['KeyQ', 'a']]))).toBe('A'); // AZERTY
  });

  it('knows browser-reserved chords', () => {
    expect(isReserved('Mod+KeyW')).toBe(true);
    expect(isReserved('KeyW')).toBe(false);
  });
});

describe('registry', () => {
  it('has unique ids and no conflicts among the defaults', () => {
    expect(new Set(ACTIONS.map((a) => a.id)).size).toBe(ACTIONS.length);
    expect(findConflicts(effectiveBindings({}), () => 'label').size).toBe(0);
  });

  it('applies overrides, including unbinding', () => {
    const b = effectiveBindings({'frame.next': ['KeyL'], 'pan.right': [], 'gone.action': ['KeyP']});
    const map = chordMap(b);
    expect(map.get('KeyL')).toBe('frame.next');
    expect(map.get('KeyD')).toBeUndefined();
    expect(map.get('ArrowRight')).toBeUndefined();
    expect(map.get('KeyA')).toBe('frame.prev');
  });

  it('finds conflicts and stores only real changes', () => {
    const b = effectiveBindings({'zoom.in': ['KeyE', 'KeyD']});
    expect(findConflicts(b, () => 'label').get('KeyD')).toEqual(['frame.next', 'zoom.in']);
    expect(compactOverrides({'frame.next': ['KeyD', 'ArrowRight'], 'zoom.in': ['KeyP'], nope: ['KeyX']})).toEqual({'zoom.in': ['KeyP']});
  });
});
