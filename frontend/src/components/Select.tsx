/** A native <select> in the SDK's select style (`setting-select-input`: no native appearance, dark colour
 * scheme, drawn chevron), so it looks the same on every platform: WebKitGTK otherwise draws a light GTK
 * widget. Takes the same props as <select>; `compact` is the smaller size for toolbars and tables. */
import type {SelectHTMLAttributes} from 'react';

export function Select({compact, className, ...props}: SelectHTMLAttributes<HTMLSelectElement> & {compact?: boolean}) {
  return (
    <span className={`setting-select-input${compact ? ' sc-control-compact' : ''}${className ? ` ${className}` : ''}`}>
      <select {...props} />
    </span>
  );
}
