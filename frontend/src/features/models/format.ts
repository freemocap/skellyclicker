/** Shared formatting for runs and models. */
import type {RunRecord} from '../../api/api';

export type RunState = NonNullable<RunRecord['state']>;
const ACTIVE: ReadonlySet<string> = new Set(['queued', 'preparing', 'training', 'evaluating']);

export function isActive(state: string | undefined): boolean {
  return !!state && ACTIVE.has(state);
}

/** "4.68 px", or "—" when there's no value. */
export function formatPx(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) ? '—' : `${value.toFixed(2)} px`;
}
