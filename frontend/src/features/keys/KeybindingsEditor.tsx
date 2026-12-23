/** Settings → Keyboard shortcuts (04 §User-settable bindings): press-to-record, conflict
 * warnings, refusal of browser-reserved keys, reset, and JSON import/export. Changes save at
 * once to the user settings (only differences from the defaults are stored). */
import {ButtonSm} from '@freemocap/ui';
import {useEffect, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {apiErrorMessage, useGetUserSettingsQuery, usePutUserSettingsMutation} from '../../api/api';
import {ACTIONS, ACTION_BY_ID, CATEGORIES, compactOverrides, effectiveBindings, type ActionId} from './actions';
import {chordFromEvent, findConflicts, formatChord, isReserved, normalizeChord, type Chord} from './chords';
import {useLayoutMap} from './useShortcuts';
import {Button} from '../../components/Button';

/** Parse an exported file: `{action: [chord, …]}` (or `{keybindings: {…}}`). */
export function parseBindingsFile(text: string): Record<string, Chord[]> {
  const data = JSON.parse(text) as unknown;
  const body = data && typeof data === 'object' && 'keybindings' in data ? (data as {keybindings: unknown}).keybindings : data;
  if (!body || typeof body !== 'object' || Array.isArray(body)) throw new Error('expected an object of action → keys');
  const out: Record<string, Chord[]> = {};
  for (const [id, value] of Object.entries(body)) {
    if (!ACTION_BY_ID.has(id)) continue;
    const list = typeof value === 'string' ? [value] : Array.isArray(value) ? value : null;
    if (!list) throw new Error(`keys for ${id} must be a list`);
    out[id] = list.map((c) => {
      const chord = typeof c === 'string' ? normalizeChord(c) : null;
      if (!chord) throw new Error(`not a key: ${String(c)}`);
      return chord;
    });
  }
  return out;
}

export function KeybindingsEditor() {
  const {t} = useTranslation();
  const layout = useLayoutMap();
  const settings = useGetUserSettingsQuery();
  const [save, saving] = usePutUserSettingsMutation();
  const overrides = settings.data?.keybindings ?? {};
  const bindings = effectiveBindings(overrides);
  const conflicts = findConflicts(bindings, () => 'label');
  const [recording, setRecording] = useState<ActionId | null>(null);
  const [message, setMessage] = useState<{action: string | null; text: string} | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const write = (next: Record<string, readonly Chord[]>) => {
    if (!settings.data) return;
    void save({userSettings: {...settings.data, keybindings: compactOverrides(next)}});
  };
  const setKeys = (id: ActionId, chords: readonly Chord[]) => write({...overrides, [id]: chords});
  const label = (id: string) => t(`keys.actions.${id}`);

  // Recording: the next chord pressed is added to the action. Esc cancels.
  useEffect(() => {
    if (!recording) return;
    const onKey = (e: KeyboardEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (e.code === 'Escape' && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey) {
        setRecording(null);
        return;
      }
      const chord = chordFromEvent(e);
      if (!chord) return; // a modifier on its own: keep waiting
      setRecording(null);
      if (isReserved(chord)) {
        setMessage({action: recording, text: t('keys.reserved', {key: formatChord(chord, undefined, layout)})});
        return;
      }
      const current = bindings.get(recording) ?? [];
      if (current.includes(chord)) return;
      setMessage(null); // a shared key shows as a conflict on both actions
      setKeys(recording, [...current, chord]);
    };
    window.addEventListener('keydown', onKey, {capture: true});
    return () => window.removeEventListener('keydown', onKey, {capture: true});
  });

  const exportFile = () => {
    const blob = new Blob([JSON.stringify({keybindings: compactOverrides(overrides)}, null, 2)], {type: 'application/json'});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'skellyclicker-keybindings.json';
    a.click();
    URL.revokeObjectURL(a.href);
  };
  const importFile = async (file: File) => {
    try {
      write(parseBindingsFile(await file.text()));
      setMessage({action: null, text: t('keys.imported')});
    } catch (e) {
      setMessage({action: null, text: t('keys.importFailed', {message: e instanceof Error ? e.message : String(e)})});
    }
  };
  const error = apiErrorMessage(saving.error);
  const customized = Object.keys(compactOverrides(overrides)).length > 0;

  return (
    <section className="sc-card sc-keybindings" id="shortcuts" aria-labelledby="shortcuts-title">
      <div className="sc-row">
        <h3 id="shortcuts-title" className="sc-subtitle">{t('keys.settingsTitle')}</h3>
        <span className="sc-spacer" />
        <ButtonSm text={t('keys.export')} buttonType="secondary" onClick={exportFile} />
        <ButtonSm text={t('keys.import')} buttonType="secondary" onClick={() => fileInput.current?.click()} />
        <ButtonSm text={t('keys.resetAll')} buttonType="secondary" disabled={!customized} onClick={() => write({})} />
        <input
          ref={fileInput}
          type="file"
          accept="application/json,.json"
          hidden
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (file) void importFile(file);
          }}
        />
      </div>
      <p className="sc-help">{t('keys.settingsHelp')}</p>
      {message && message.action === null && <p className="sc-notice" role="status">{message.text}</p>}
      {error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: error})}</p>}
      {CATEGORIES.map((category) => (
        <div key={category} className="sc-keybinding-group">
          <h4>{t(`keys.categories.${category}`)}</h4>
          {ACTIONS.filter((a) => a.category === category).map((a) => {
            const chords = bindings.get(a.id) ?? [];
            const changed = a.id in compactOverrides(overrides);
            const shared = chords.flatMap((c) => (conflicts.get(c) ?? []).filter((id) => id !== a.id).map((id) => ({c, id})));
            return (
              <div key={a.id} className="sc-keybinding" data-action={a.id}>
                <span className="sc-keybinding-label">{label(a.id)}</span>
                <span className="sc-keybinding-keys">
                  {chords.map((c) => (
                    <button
                      key={c}
                      type="button"
                      className="sc-key-chip"
                      title={t('keys.remove', {key: formatChord(c, undefined, layout)})}
                      aria-label={t('keys.remove', {key: formatChord(c, undefined, layout)})}
                      onClick={() => setKeys(a.id, chords.filter((x) => x !== c))}
                    >
                      <kbd>{formatChord(c, undefined, layout)}</kbd> ×
                    </button>
                  ))}
                  {chords.length === 0 && <span className="sc-muted">{t('keys.unbound')}</span>}
                  <Button
                    className={`sc-key-add${recording === a.id ? ' is-recording' : ''}`}
                    onClick={() => {
                      setMessage(null);
                      setRecording(recording === a.id ? null : a.id);
                    }}
                  >
                    {recording === a.id ? t('keys.pressKey') : t('keys.add')}
                  </Button>
                  {changed && (
                    <Button onClick={() => write({...overrides, [a.id]: a.defaultKeys})}>
                      {t('keys.reset')}
                    </Button>
                  )}
                </span>
                {shared.length > 0 && (
                  <span className="sc-keybinding-warning" role="note">
                    {shared.map(({c, id}) => t('keys.conflict', {key: formatChord(c, undefined, layout), action: label(id)})).join(' · ')}
                    {' '}
                    {t('keys.conflictRule')}
                  </span>
                )}
                {message && message.action === a.id && <span className="sc-keybinding-warning" role="status">{message.text}</span>}
              </div>
            );
          })}
        </div>
      ))}
    </section>
  );
}
