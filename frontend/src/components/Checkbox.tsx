/** FreeMoCap's Checkbox (freemocap-ui `components/ui-components/Checkbox.tsx`): the SDK ships its stylesheet
 * (`checkbox.css`: the drawn box, the whole label as hit area) but doesn't export the component. Use it for
 * one choice among several in a row (groups, statuses); a setting that is on or off is a SettingToggleSwitch. */
import type {ReactNode} from 'react';

export function Checkbox({label, detail, title, checked, onChange, disabled = false, className = ''}: {
  label: string;
  /** A fact shown after the label, muted (a frame count, say). Not part of the accessible name. */
  detail?: ReactNode;
  /** A hover explanation, for toolbars and rails where there is no row to hang a help icon on. */
  title?: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <label title={title} className={`checkbox text-nowrap button p-2 select-none cursor-pointer ${disabled ? 'opacity-50 cursor-not-allowed' : ''} ${className}`.trim()}>
      <input type="checkbox" className="button flex-shrink-0" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <p className="text-gray text md text-align-left">{label}</p>
      {detail != null && <span className="sc-muted tabular" aria-hidden="true">{detail}</span>}
    </label>
  );
}
