/** A form row: a label tied to its control by id (wrapping a <select> in its <label> would put
 * the options' text in the control's accessible name). */
import {cloneElement, useId, type ReactElement, type ReactNode} from 'react';

export function Field({label, help, children}: {label: string; help?: ReactNode; children: ReactElement<{id?: string}>}) {
  const id = useId();
  const control = cloneElement(children, {id});
  return (
    <div className="sc-field">
      <label htmlFor={id}>{label}</label>
      {help ? (
        <span className="sc-field-stack">
          {control}
          <span className="sc-help">{help}</span>
        </span>
      ) : (
        control
      )}
    </div>
  );
}
