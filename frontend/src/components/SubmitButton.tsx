/** A submit button that says why it can't be used: disabled, with the reason as a tooltip
 * (and announced to screen readers), instead of silently doing nothing. */
import {ButtonSm} from '@freemocap/ui';

export function SubmitButton({text, disabledReason, busy, onClick}: {
  text: string;
  /** Null when the form can be submitted. */
  disabledReason: string | null;
  busy?: boolean;
  /** Omit for a form's submit button. */
  onClick?: () => void;
}) {
  const disabled = !!disabledReason || !!busy;
  return (
    <span className="sc-submit">
      <ButtonSm
        text={text}
        buttonType="accent-outline"
        disabled={disabled}
        tooltip={!!disabledReason}
        tooltipText={disabledReason ?? ''}
        tooltipPosition="pos-top"
        onClick={onClick}
      />
      {disabledReason && <span className="sc-sr-only">{disabledReason}</span>}
    </span>
  );
}
