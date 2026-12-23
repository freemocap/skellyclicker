/** Design-system colour tokens for canvas drawing, which can't take `var(--…)`. Read from the stylesheet
 * (`@freemocap/ui/styles.css` sets them on :root), so canvases follow the same theme as the CSS. */

export function token(name: `--${string}`): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}
