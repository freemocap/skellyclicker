/** Keyboard dispatch through the action registry (04 §User-settable bindings). */
import {useEffect, useMemo, useRef, useState} from 'react';
import {useGetUserSettingsQuery} from '../../api/api';
import {chordMap, effectiveBindings, ACTION_BY_ID, type ActionId} from './actions';
import {chordFromEvent} from './chords';

/** The user's effective bindings (defaults + overrides from user settings). */
export function useBindings() {
  const settings = useGetUserSettingsQuery();
  const overrides = settings.data?.keybindings;
  return useMemo(() => effectiveBindings(overrides), [overrides]);
}

export type ShortcutHandlers = Partial<Record<ActionId, (info: {repeat: boolean}) => void>>;

/** True when keys belong to something else: typing in a field, or a dialog is open. */
export function keysBelongElsewhere(target: EventTarget | null): boolean {
  if (target instanceof HTMLElement && target.closest('input, textarea, select, [contenteditable="true"]')) {
    // Checkboxes and buttons don't take typing.
    if (!(target instanceof HTMLInputElement && ['checkbox', 'radio', 'button', 'range'].includes(target.type))) return true;
  }
  return !!document.querySelector('dialog[open]');
}

/** Runs `handlers[action]` for bound chords while mounted. Handlers may change every render. */
export function useShortcuts(handlers: ShortcutHandlers, enabled = true): void {
  const bindings = useBindings();
  const map = useMemo(() => chordMap(bindings), [bindings]);
  const ref = useRef(handlers);
  ref.current = handlers;
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (keysBelongElsewhere(e.target)) return;
      const chord = chordFromEvent(e);
      if (!chord) return;
      const action = map.get(chord);
      const handler = action ? ref.current[action] : undefined;
      if (!action || !handler) return;
      e.preventDefault();
      if (e.repeat && !ACTION_BY_ID.get(action)?.repeat) return;
      handler({repeat: e.repeat});
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [map, enabled]);
}

/** Key labels for the user's keyboard layout, where the browser offers them (Chromium). */
export function useLayoutMap(): ReadonlyMap<string, string> | undefined {
  const [layout, setLayout] = useState<ReadonlyMap<string, string>>();
  useEffect(() => {
    const keyboard = (navigator as {keyboard?: {getLayoutMap?: () => Promise<ReadonlyMap<string, string>>}}).keyboard;
    keyboard?.getLayoutMap?.().then(setLayout, () => undefined);
  }, []);
  return layout;
}
