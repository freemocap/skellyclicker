/** Per-group view settings, remembered in this browser (04 §Layout): layout, overlay
 * toggles, image adjustments, and for unsynchronized groups which video was active and
 * each video's frame. Pane sizes are remembered by the panel group itself (`autoSaveId`). */
import {NO_ADJUSTMENTS, type Adjustments} from './views/imageRenderer';
import {LAYOUT_MODES, type LayoutMode} from './layout';

export interface GroupViewPrefs {
  layout?: LayoutMode;
  showNames?: boolean;
  showLabels?: boolean;
  showEpipolar?: boolean;
  adjustments?: Adjustments;
  activeVideoId?: string | null;
  /** Unsynchronized groups: each video's own current frame. */
  frames?: Record<string, number>;
}

const PREFIX = 'skellyclicker.labeling.group.';

export function prefsKey(groupId: string): string {
  return PREFIX + groupId;
}

/** The remembered settings, keeping only well-formed values (anything else is dropped). */
export function loadGroupPrefs(groupId: string, storage: Pick<Storage, 'getItem'> | undefined = globalThis.localStorage): GroupViewPrefs {
  let raw: unknown;
  try {
    raw = JSON.parse(storage?.getItem(prefsKey(groupId)) ?? 'null');
  } catch {
    return {};
  }
  if (!raw || typeof raw !== 'object') return {};
  const r = raw as Record<string, unknown>;
  const out: GroupViewPrefs = {};
  if (LAYOUT_MODES.includes(r.layout as LayoutMode)) out.layout = r.layout as LayoutMode;
  if (typeof r.showNames === 'boolean') out.showNames = r.showNames;
  if (typeof r.showLabels === 'boolean') out.showLabels = r.showLabels;
  if (typeof r.showEpipolar === 'boolean') out.showEpipolar = r.showEpipolar;
  const a = r.adjustments as Record<string, unknown> | undefined;
  if (a && typeof a === 'object') {
    const num = (k: 'brightness' | 'contrast' | 'gamma') => (typeof a[k] === 'number' && Number.isFinite(a[k]) ? (a[k] as number) : NO_ADJUSTMENTS[k]);
    out.adjustments = {brightness: num('brightness'), contrast: num('contrast'), gamma: num('gamma'), invert: a.invert === true};
  }
  if (typeof r.activeVideoId === 'string') out.activeVideoId = r.activeVideoId;
  if (r.frames && typeof r.frames === 'object') {
    out.frames = Object.fromEntries(
      Object.entries(r.frames as Record<string, unknown>).filter((e): e is [string, number] => Number.isInteger(e[1])),
    );
  }
  return out;
}

export function saveGroupPrefs(groupId: string, prefs: GroupViewPrefs, storage: Pick<Storage, 'setItem'> | undefined = globalThis.localStorage): void {
  try {
    storage?.setItem(prefsKey(groupId), JSON.stringify(prefs));
  } catch {
    // Storage full or unavailable: settings just aren't remembered.
  }
}
