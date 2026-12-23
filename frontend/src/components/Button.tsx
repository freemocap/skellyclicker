/** The SDK's small button (`ButtonSm`'s markup and classes, as FreeMoCap also writes it by hand: `button sm
 * secondary`) for the cases ButtonSm can't take: inside a <form> (ButtonSm sets no `type`, so it would submit),
 * content that isn't plain text, a `title` tooltip that must not replace the accessible name (ButtonSm uses
 * `title` as its aria-label), or extra button attributes. Use ButtonSm everywhere else.
 *
 * Variants follow FreeMoCap's hierarchy: `quaternary` (default) for quiet actions and Cancel, `secondary` for
 * working actions in a row or panel, `primary accent` for the one action that completes a dialog, `btn-danger`
 * for destructive confirmations. */
import type {ButtonHTMLAttributes} from 'react';
import {Link, type LinkProps} from 'react-router-dom';

export type ButtonVariant = 'quaternary' | 'secondary' | 'primary accent' | 'btn-danger';

const classes = (variant: ButtonVariant, className?: string) =>
  `button-sm-group gap-1 br-1 button items-center sm fit-content flex-inline text-left text-black ${variant}${className ? ` ${className}` : ''}`;

export function Button({variant = 'quaternary', className, type = 'button', children, ...props}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant;
}) {
  return (
    <button type={type} className={classes(variant, className)} {...props}>
      <p className="text-gray text-nowrap text bg text-align-left">{children}</p>
    </button>
  );
}

/** A router link drawn as the same button: navigation stays a link (middle-click, "open in new tab"). */
export function LinkButton({variant = 'quaternary', className, children, ...props}: LinkProps & {variant?: ButtonVariant}) {
  return (
    <Link className={`${classes(variant, className)} text-decoration-none`} {...props}>
      <p className="text-gray text-nowrap text bg text-align-left">{children}</p>
    </Link>
  );
}
