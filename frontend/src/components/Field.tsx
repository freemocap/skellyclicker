/** A form row: the SDK's SettingRow (label and help icon on the left, the control in the settings control
 * column), as FreeMoCap lays out every setting. `info` is required, as SettingRow requires it: explanations
 * open from the help icon instead of standing as visible prose. The row's label is a plain span, so the
 * control is named for assistive technology: a native input, select or textarea, or our Select, gets
 * `aria-label={label}` unless it has one. Anything else names itself (ValueSelector and SettingSelectInput
 * take `label`; a group of checkboxes takes role="group" and aria-label). Put consecutive rows in a
 * `.sc-settings` container so they space like SDK settings. */
import {SettingRow} from '@freemocap/ui';
import {cloneElement, type ReactElement, type ReactNode} from 'react';
import {Select} from './Select';

const NAMED_BY_ROW = new Set<unknown>(['input', 'select', 'textarea', Select]);

export function Field({label, info, inactive, children}: {
  label: string;
  info: ReactNode;
  /** The setting that governs this row is off: the row stays readable but inert. */
  inactive?: boolean;
  children: ReactElement<{'aria-label'?: string}>;
}) {
  const control = NAMED_BY_ROW.has(children.type) && !children.props['aria-label'] ? cloneElement(children, {'aria-label': label}) : children;
  return <SettingRow label={label} info={{title: label, text: info}} control={control} inactive={inactive} />;
}
