/** A path row: a text box with a "Browse…" button that opens the picker, in the SDK's settings row. Typing
 * (or pasting) a path still works, which the SDK's display-only SettingFilePath doesn't allow. */
import {useState, type ReactNode} from 'react';
import {useTranslation} from 'react-i18next';
import {Button} from './Button';
import {Field} from './Field';
import {PathPicker, type PickerMode, type PlaceKey} from './PathPicker';

export function PathField({label, info, value, onChange, mode, remember, placeholder, pickerTitle, extensions}: {
  label: string;
  info: ReactNode;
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
  return (
    <>
      <Field label={label} info={info}>
        <span className="sc-path-input">
          <input className="setting-text-input sc-mono" aria-label={label} value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} />
          <Button variant="secondary" onClick={() => setPicking(true)}>
            {t('picker.browse')}
          </Button>
        </span>
      </Field>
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
    </>
  );
}
