/** A path text box with a "Browse…" button that opens the picker. Typing still works. */
import {useId, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {PathPicker, type PickerMode, type PlaceKey} from './PathPicker';

export function PathField({label, value, onChange, mode, remember, placeholder, pickerTitle, extensions}: {
  label: string;
  value: string;
  onChange: (path: string) => void;
  mode: Exclude<PickerMode, 'videos'>;
  remember: PlaceKey;
  placeholder?: string;
  pickerTitle?: string;
  extensions?: string[];
}) {
  const {t} = useTranslation();
  const [picking, setPicking] = useState(false);
  const id = useId();
  return (
    <div className="sc-field">
      <label htmlFor={id}>{label}</label>
      <div className="sc-path-input">
        <input id={id} className="sc-mono" value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} />
        <button type="button" className="sc-link sc-browse" onClick={() => setPicking(true)}>
          {t('picker.browse')}
        </button>
      </div>
      {picking && (
        <PathPicker
          title={pickerTitle ?? label}
          mode={mode}
          remember={remember}
          start={value.trim() || undefined}
          extensions={extensions}
          onChoose={([p]) => p && onChange(p)}
          onClose={() => setPicking(false)}
        />
      )}
    </div>
  );
}
