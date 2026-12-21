/** Folder / video-file picker backed by the backend's `/api/fs/browse` (the browser can't
 * open native dialogs). Tauri mode (M6) can swap in native dialogs behind the same props.
 *
 * Modes:
 * - `folder`: choose the folder being shown.
 * - `project`: choose a SkellyClicker project folder (double-click one to open it).
 * - `videos`: tick video files, possibly across folders.
 * - `file`: choose one file with one of `extensions` (click to select, double-click to choose).
 */
import {PipelineDialog} from '@freemocap/ui';
import {useEffect, useMemo, useState, type KeyboardEvent} from 'react';
import {createPortal} from 'react-dom';
import {useTranslation} from 'react-i18next';
import {
  apiErrorMessage,
  useBrowseQuery,
  useGetUserStateQuery,
  usePatchUserStateMutation,
  type FsEntry,
} from '../api/api';
import {SubmitButton} from './SubmitButton';

export type PickerMode = 'folder' | 'project' | 'videos' | 'file';
/** Which remembered folder (user state `last_dirs`) the picker starts in and updates. */
export type PlaceKey = 'projects' | 'recordings' | 'imports' | 'envs';

export interface PathPickerProps {
  title: string;
  mode: PickerMode;
  remember: PlaceKey;
  /** Start here instead of the remembered folder (e.g. the field's current value). */
  start?: string;
  /** `file` mode: lower-case extensions to show, e.g. `['.csv']`. */
  extensions?: string[];
  onChoose: (paths: string[]) => void;
  onClose: () => void;
}

const SHOW = {folder: 'folders', project: 'folders', videos: 'videos', file: 'all'} as const;

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(v < 10 ? 1 : 0)} ${units[i]}`;
}

export function PathPicker({title, mode, remember, start, extensions, onChoose, onClose}: PathPickerProps) {
  const {t} = useTranslation();
  const userState = useGetUserStateQuery();
  const [patchUserState] = usePatchUserStateMutation();
  const initial = start || userState.data?.last_dirs?.[remember] || undefined;
  const [path, setPath] = useState<string | undefined>(initial);
  const [typed, setTyped] = useState('');
  const [hidden, setHidden] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  // The remembered folder arrives after mount when user state wasn't cached yet.
  useEffect(() => {
    if (path === undefined && initial) setPath(initial);
  }, [initial, path]);

  const listing = useBrowseQuery(
    {path: path ?? null, show: SHOW[mode], hidden},
    {refetchOnMountOrArgChange: true, skip: userState.isLoading && !start},
  );
  const raw = listing.currentData ?? listing.data;
  const data = useMemo(() => {
    if (!raw || mode !== 'file' || !extensions) return raw;
    const keep = (e: FsEntry) => e.is_dir || extensions.some((x) => e.name.toLowerCase().endsWith(x));
    return {...raw, entries: raw.entries.filter(keep)};
  }, [raw, mode, extensions]);
  useEffect(() => {
    if (data) setTyped(data.path);
  }, [data]);

  const videos = useMemo(() => (data?.entries ?? []).filter((e) => !e.is_dir), [data]);
  const allTicked = videos.length > 0 && videos.every((v) => selected.includes(v.path));

  const choose = (paths: string[], folder: string) => {
    void patchUserState({body: {last_dirs: {[remember]: folder}}});
    onChoose(paths);
    onClose();
  };
  const toggle = (p: string) => setSelected((s) => (s.includes(p) ? s.filter((x) => x !== p) : [...s, p]));
  const open = (entry: FsEntry) => {
    if (entry.is_dir) setPath(entry.path);
    else if (mode === 'videos') toggle(entry.path);
    else if (mode === 'file') setSelected([entry.path]);
  };
  const onRowKey = (e: KeyboardEvent, entry: FsEntry) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      open(entry);
    }
  };

  let action: {text: string; reason: string | null; run: () => void} | null = null;
  if (data) {
    if (mode === 'folder') {
      action = {text: t('picker.chooseFolder'), reason: null, run: () => choose([data.path], data.path)};
    } else if (mode === 'project') {
      action = {
        text: t('picker.openProject'),
        reason: data.is_project ? null : t('picker.notProject'),
        run: () => choose([data.path], data.parent ?? data.path),
      };
    } else if (mode === 'file') {
      action = {
        text: t('picker.chooseFile'),
        reason: selected.length ? null : t('picker.selectFile'),
        run: () => choose(selected, data.path),
      };
    } else {
      action = {
        text: t('picker.addVideos', {count: selected.length}),
        reason: selected.length ? null : t('picker.selectVideos'),
        run: () => choose(selected, data.path),
      };
    }
  }
  const error = apiErrorMessage(listing.error);

  // Portal: the picker is opened from inside forms, and its buttons must not submit them.
  return createPortal(
    <PipelineDialog title={title} onClose={onClose}>
      <div className="sc-picker">
        <nav className="sc-picker-places" aria-label={t('picker.places')}>
          {data?.places.map((p) => (
            <button key={p.path} type="button" className="sc-link" onClick={() => setPath(p.path)} title={p.path}>
              {p.name}
            </button>
          ))}
        </nav>
        <div className="sc-picker-main">
          <div className="sc-row">
            <button type="button" className="sc-link" disabled={!data?.parent} onClick={() => data?.parent && setPath(data.parent)}>
              {t('picker.up')}
            </button>
            <input
              className="sc-picker-path sc-mono"
              aria-label={t('picker.path')}
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  setPath(typed.trim());
                }
              }}
            />
            <label className="sc-row sc-muted">
              <input type="checkbox" checked={hidden} onChange={(e) => setHidden(e.target.checked)} />
              {t('picker.hidden')}
            </label>
          </div>
          {data && !data.exists && mode !== 'file' && <p className="sc-help">{t('picker.missing', {requested: data.requested, shown: data.path})}</p>}
          {error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: error})}</p>}
          {mode === 'videos' && videos.length > 0 && (
            <label className="sc-row sc-muted">
              <input
                type="checkbox"
                checked={allTicked}
                onChange={() =>
                  setSelected((s) =>
                    allTicked ? s.filter((p) => !videos.some((v) => v.path === p)) : [...new Set([...s, ...videos.map((v) => v.path)])],
                  )
                }
              />
              {t('picker.selectAll', {count: videos.length})}
            </label>
          )}
          <ul className="sc-picker-list" role="listbox" aria-label={data?.path} aria-multiselectable={mode === 'videos'}>
            {data?.entries.length === 0 && <li className="sc-muted sc-picker-empty">{t(mode === 'videos' ? 'picker.emptyVideos' : mode === 'file' ? 'picker.emptyFiles' : 'picker.emptyFolders')}</li>}
            {data?.entries.map((entry) => {
              const ticked = selected.includes(entry.path);
              return (
                <li
                  key={entry.path}
                  role="option"
                  aria-selected={ticked}
                  tabIndex={0}
                  className={`sc-picker-row${entry.is_project ? ' is-project' : ''}`}
                  onClick={() => open(entry)}
                  onDoubleClick={() => {
                    if (mode === 'project' && entry.is_project) choose([entry.path], data.path);
                    if (mode === 'file' && !entry.is_dir) choose([entry.path], data.path);
                  }}
                  onKeyDown={(e) => onRowKey(e, entry)}
                >
                  {mode === 'videos' && !entry.is_dir ? (
                    <input type="checkbox" tabIndex={-1} checked={ticked} readOnly aria-hidden />
                  ) : (
                    <span className="sc-picker-icon" aria-hidden>{entry.is_dir ? '▸' : ''}</span>
                  )}
                  <span className="sc-ellipsis">{entry.name}</span>
                  {entry.is_project && <span className="sc-tag">{t('picker.project')}</span>}
                  <span className="sc-muted tabular">{entry.size != null ? formatBytes(entry.size) : ''}</span>
                </li>
              );
            })}
          </ul>
          {data?.truncated && <p className="sc-help">{t('picker.truncated')}</p>}
          <div className="sc-row sc-picker-footer">
            {mode === 'videos' && selected.length > 0 && (
              <span className="sc-muted">{t('picker.selected', {count: selected.length})}</span>
            )}
            <span className="sc-spacer" />
            <button type="button" className="sc-link" onClick={onClose}>{t('picker.cancel')}</button>
            {action && <SubmitButton text={action.text} disabledReason={action.reason} onClick={action.run} />}
          </div>
        </div>
      </div>
    </PipelineDialog>,
    document.body,
  );
}
