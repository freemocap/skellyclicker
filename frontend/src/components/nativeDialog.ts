/** Native file dialogs in the desktop app (M6, desktop/README.md). The page there is the
 * backend's own (http://127.0.0.1), and the Tauri shell lets that origin call the dialog
 * plugin; the paths it returns are on the same machine as the backend. In a browser
 * (`skellyclicker serve`) there is no native dialog: PathPicker shows its own browser. */
import {isTauri} from '@tauri-apps/api/core';
import type {PickerMode} from './PathPicker';

/** Same list as the backend's `api/fs.py` VIDEO_EXTENSIONS. */
export const VIDEO_EXTENSIONS = ['mp4', 'mov', 'avi', 'mkv', 'm4v', 'webm', 'mpg', 'mpeg', 'mts', 'm2ts', 'wmv'];

export const hasNativeDialogs = (): boolean => isTauri();

/** The chosen paths (empty if cancelled). */
export async function pickNative({mode, title, start, extensions, videosLabel}: {
  mode: PickerMode;
  title: string;
  start?: string;
  /** `file` mode: e.g. `['.csv']`. */
  extensions?: string[];
  videosLabel: string;
}): Promise<string[]> {
  const {open} = await import('@tauri-apps/plugin-dialog');
  const filters =
    mode === 'videos'
      ? [{name: videosLabel, extensions: VIDEO_EXTENSIONS}]
      : mode === 'file' && extensions?.length
        ? [{name: extensions.join(', '), extensions: extensions.map((x) => x.replace(/^\./, ''))}]
        : undefined;
  const result = await open({
    title,
    defaultPath: start,
    directory: mode === 'folder' || mode === 'project',
    multiple: mode === 'videos',
    filters,
  });
  if (result === null) return [];
  return Array.isArray(result) ? result : [result];
}
