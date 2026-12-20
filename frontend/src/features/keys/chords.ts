/** Key chords (04 §User-settable bindings). A chord is a string such as `KeyD`, `Shift+KeyA`
 * or `Mod+Shift+KeyZ`: modifiers in a fixed order, then a `KeyboardEvent.code`, so letters
 * are physical keys (w/a/s/d stay together on AZERTY). `Mod` is Cmd on macOS and Ctrl
 * elsewhere; `Ctrl` on macOS is the real Control key. */

export type Chord = string;

const MODIFIER_ORDER = ['Mod', 'Ctrl', 'Alt', 'Shift'] as const;
const MODIFIER_CODES = new Set([
  'ShiftLeft', 'ShiftRight', 'ControlLeft', 'ControlRight', 'AltLeft', 'AltRight', 'MetaLeft', 'MetaRight', 'CapsLock', 'Fn', 'OSLeft', 'OSRight',
]);

export const IS_MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

interface KeyLike {
  code: string;
  key?: string;
  shiftKey: boolean;
  ctrlKey: boolean;
  altKey: boolean;
  metaKey: boolean;
}

/** The chord an event stands for, or null for a bare modifier press. */
export function chordFromEvent(e: KeyLike, mac = IS_MAC): Chord | null {
  if (!e.code || MODIFIER_CODES.has(e.code)) return null;
  const mods: string[] = [];
  if (mac ? e.metaKey : e.ctrlKey) mods.push('Mod');
  if (mac && e.ctrlKey) mods.push('Ctrl');
  if (e.altKey) mods.push('Alt');
  if (e.shiftKey) mods.push('Shift');
  return [...mods, e.code].join('+');
}

/** Canonical spelling: known modifiers in order, then the code. Null if malformed. */
export function normalizeChord(chord: string): Chord | null {
  const parts = chord.split('+').map((p) => p.trim()).filter(Boolean);
  const code = parts.pop();
  if (!code || MODIFIER_CODES.has(code) || MODIFIER_ORDER.some((m) => m.toLowerCase() === code.toLowerCase())) return null;
  const mods = new Set<string>();
  for (const p of parts) {
    const m = MODIFIER_ORDER.find((o) => o.toLowerCase() === p.toLowerCase());
    if (!m) return null;
    mods.add(m);
  }
  return [...MODIFIER_ORDER.filter((m) => mods.has(m)), code].join('+');
}

const CODE_LABELS: Record<string, string> = {
  ArrowLeft: '←', ArrowRight: '→', ArrowUp: '↑', ArrowDown: '↓', Space: 'Space', Enter: 'Enter', Escape: 'Esc', Tab: 'Tab',
  Backspace: '⌫', Delete: 'Del', Comma: ',', Period: '.', Slash: '/', Semicolon: ';', Quote: "'", BracketLeft: '[',
  BracketRight: ']', Backslash: '\\', Minus: '-', Equal: '=', Backquote: '`', PageUp: 'PgUp', PageDown: 'PgDn', Home: 'Home', End: 'End',
};

/** How to show a chord. `layout` maps codes to the user's layout (navigator.keyboard). */
export function formatChord(chord: Chord, mac = IS_MAC, layout?: ReadonlyMap<string, string>): string {
  const parts = chord.split('+');
  const code = parts.pop()!;
  const fromLayout = layout?.get(code);
  const key =
    fromLayout && fromLayout.trim() ? fromLayout.toUpperCase()
    : code.startsWith('Key') ? code.slice(3)
    : code.startsWith('Digit') ? code.slice(5)
    : code.startsWith('Numpad') ? `Num${code.slice(6)}`
    : (CODE_LABELS[code] ?? code);
  const mods = parts.map((m) =>
    mac ? ({Mod: '⌘', Ctrl: '⌃', Alt: '⌥', Shift: '⇧'} as Record<string, string>)[m] ?? m : m === 'Mod' ? 'Ctrl' : m,
  );
  return mac ? [...mods, key].join('') : [...mods, key].join('+');
}

/** Chords the browser keeps for itself (tabs, windows, address bar, reload, find, print...).
 * The binding editor refuses them with an explanation. */
const RESERVED = new Set([
  'Mod+KeyW', 'Mod+KeyT', 'Mod+KeyN', 'Mod+Shift+KeyN', 'Mod+Shift+KeyT', 'Mod+Shift+KeyW', 'Mod+KeyQ', 'Mod+KeyL', 'Mod+KeyR',
  'Mod+Shift+KeyR', 'Mod+KeyP', 'Mod+KeyF', 'Mod+KeyH', 'Mod+KeyM', 'Mod+Tab', 'Mod+Shift+Tab', 'Ctrl+Tab', 'Ctrl+Shift+Tab',
  'Mod+Digit1', 'Mod+Digit2', 'Mod+Digit3', 'Mod+Digit4', 'Mod+Digit5', 'Mod+Digit6', 'Mod+Digit7', 'Mod+Digit8', 'Mod+Digit9',
  'F5', 'F11', 'F12', 'Alt+ArrowLeft', 'Alt+ArrowRight', 'Alt+F4',
]);

export function isReserved(chord: Chord): boolean {
  return RESERVED.has(chord);
}

/** Bindings that give one chord to several actions in the same scope. */
export function findConflicts(
  bindings: ReadonlyMap<string, readonly Chord[]>,
  scopeOf: (actionId: string) => string,
): Map<string, string[]> {
  const byChord = new Map<string, string[]>();
  for (const [action, chords] of bindings) {
    for (const chord of chords) {
      const key = `${scopeOf(action)}|${chord}`;
      byChord.set(key, [...(byChord.get(key) ?? []), action]);
    }
  }
  const out = new Map<string, string[]>();
  for (const [key, actions] of byChord) if (actions.length > 1) out.set(key.split('|')[1]!, actions);
  return out;
}
