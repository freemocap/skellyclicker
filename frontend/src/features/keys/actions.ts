/** The action registry (04 §User-settable bindings): every keyboard action once, with its
 * default keys. The key handler, the help overlay and the settings page all read from it.
 * Labels are i18n keys `keys.actions.<id>`; categories are `keys.categories.<category>`.
 * Defaults are the current app's keys (04 §Defaults) plus the new ones. */
import type {Chord} from './chords';

export type Category = 'frames' | 'points' | 'view' | 'display' | 'edit' | 'app';

export interface ActionDef {
  id: string;
  category: Category;
  defaultKeys: readonly Chord[];
  /** Held keys repeat (frame stepping); others ignore auto-repeat. */
  repeat?: boolean;
}

export const ACTIONS = [
  {id: 'frame.prev', category: 'frames', defaultKeys: ['KeyA', 'ArrowLeft'], repeat: true},
  {id: 'frame.next', category: 'frames', defaultKeys: ['KeyD', 'ArrowRight'], repeat: true},
  {id: 'frame.back10', category: 'frames', defaultKeys: ['Shift+KeyA', 'Shift+ArrowLeft'], repeat: true},
  {id: 'frame.forward10', category: 'frames', defaultKeys: ['Shift+KeyD', 'Shift+ArrowRight'], repeat: true},
  {id: 'frame.prevLabeled', category: 'frames', defaultKeys: ['KeyF'], repeat: true},
  {id: 'frame.nextLabeled', category: 'frames', defaultKeys: ['KeyG'], repeat: true},
  {id: 'frame.first', category: 'frames', defaultKeys: ['Home']},
  {id: 'frame.last', category: 'frames', defaultKeys: ['End']},
  {id: 'frame.nextNeeded', category: 'frames', defaultKeys: ['Enter']},
  {id: 'frame.prevQueued', category: 'frames', defaultKeys: ['Shift+KeyF'], repeat: true},
  {id: 'frame.nextQueued', category: 'frames', defaultKeys: ['Shift+KeyG'], repeat: true},
  {id: 'frame.flag', category: 'frames', defaultKeys: ['KeyB']},
  {id: 'frame.skip', category: 'frames', defaultKeys: ['Shift+KeyX']},

  {id: 'keypoint.prev', category: 'points', defaultKeys: ['KeyW']},
  {id: 'keypoint.next', category: 'points', defaultKeys: ['KeyS']},
  {id: 'point.clear', category: 'points', defaultKeys: ['KeyU']},
  {id: 'point.absent', category: 'points', defaultKeys: ['KeyX']},
  {id: 'point.occluded', category: 'points', defaultKeys: ['KeyO']},
  {id: 'toggle.autoAdvance', category: 'points', defaultKeys: ['KeyC']},
  {id: 'predictions.accept', category: 'points', defaultKeys: ['KeyV']},
  {id: 'predictions.acceptAll', category: 'points', defaultKeys: ['Shift+KeyV']},
  {id: 'projections.accept', category: 'points', defaultKeys: ['KeyY']},
  {id: 'projections.acceptAll', category: 'points', defaultKeys: ['Shift+KeyY']},

  {id: 'view.next', category: 'view', defaultKeys: ['Tab']},
  {id: 'view.prev', category: 'view', defaultKeys: ['Shift+Tab']},
  {id: 'layout.cycle', category: 'view', defaultKeys: ['Backquote']},
  {id: 'zoom.in', category: 'view', defaultKeys: ['KeyE'], repeat: true},
  {id: 'zoom.out', category: 'view', defaultKeys: ['KeyQ'], repeat: true},
  {id: 'zoom.reset', category: 'view', defaultKeys: ['KeyR']},
  {id: 'pan.up', category: 'view', defaultKeys: ['KeyI'], repeat: true},
  {id: 'pan.left', category: 'view', defaultKeys: ['KeyJ'], repeat: true},
  {id: 'pan.down', category: 'view', defaultKeys: ['KeyK'], repeat: true},
  {id: 'pan.right', category: 'view', defaultKeys: ['KeyL'], repeat: true},

  {id: 'display.brightnessDown', category: 'display', defaultKeys: ['Digit1'], repeat: true},
  {id: 'display.brightnessUp', category: 'display', defaultKeys: ['Digit2'], repeat: true},
  {id: 'display.contrastDown', category: 'display', defaultKeys: ['Digit3'], repeat: true},
  {id: 'display.contrastUp', category: 'display', defaultKeys: ['Digit4'], repeat: true},
  {id: 'display.reset', category: 'display', defaultKeys: ['Digit5']},
  {id: 'toggle.names', category: 'display', defaultKeys: ['KeyN']},
  {id: 'toggle.markers', category: 'display', defaultKeys: ['Comma']},
  {id: 'predictions.toggle', category: 'display', defaultKeys: ['KeyP']},
  {id: 'toggle.epipolar', category: 'display', defaultKeys: ['KeyT']},

  {id: 'edit.undo', category: 'edit', defaultKeys: ['Mod+KeyZ'], repeat: true},
  {id: 'edit.redo', category: 'edit', defaultKeys: ['Mod+Shift+KeyZ', 'Mod+KeyY'], repeat: true},

  {id: 'help.toggle', category: 'app', defaultKeys: ['KeyH', 'Shift+Slash']},
  {id: 'app.escape', category: 'app', defaultKeys: ['Escape']},
] as const satisfies readonly ActionDef[];

export type ActionId = (typeof ACTIONS)[number]['id'];

export const ACTION_BY_ID: ReadonlyMap<string, ActionDef> = new Map(ACTIONS.map((a) => [a.id, a]));
export const CATEGORIES: readonly Category[] = ['frames', 'points', 'view', 'display', 'edit', 'app'];

export type Overrides = Readonly<Record<string, readonly Chord[]>>;

/** Effective keys per action: the user's override (any list, even empty = unbound) or the
 * default. Unknown action ids in overrides are ignored (an action removed in a later version). */
export function effectiveBindings(overrides: Overrides | undefined): Map<ActionId, readonly Chord[]> {
  return new Map(ACTIONS.map((a) => [a.id, overrides?.[a.id] ?? a.defaultKeys]));
}

/** Chord -> action, for the key handler. With a conflict the first action in registry order wins
 * (the settings page shows the conflict). */
export function chordMap(bindings: ReadonlyMap<ActionId, readonly Chord[]>): Map<Chord, ActionId> {
  const out = new Map<Chord, ActionId>();
  for (const [action, chords] of bindings) for (const c of chords) if (!out.has(c)) out.set(c, action);
  return out;
}

/** Overrides minus entries equal to the default, so settings only hold real changes. */
export function compactOverrides(overrides: Overrides): Record<string, Chord[]> {
  const out: Record<string, Chord[]> = {};
  for (const [id, chords] of Object.entries(overrides)) {
    const def = ACTION_BY_ID.get(id);
    if (!def) continue;
    const same = chords.length === def.defaultKeys.length && chords.every((c, i) => c === def.defaultKeys[i]);
    if (!same) out[id] = [...chords];
  }
  return out;
}
