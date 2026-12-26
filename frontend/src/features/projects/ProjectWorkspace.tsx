/** Project workspace: open/create/recents with no project; the group browser with one. */
import {RecordingBrowser, type BrowserEntry} from '@freemocap/ui';
import {useEffect, useState, type FormEvent} from 'react';
import {useTranslation} from 'react-i18next';
import {
  apiErrorMessage,
  useCreateProjectMutation,
  useGetUserStateQuery,
  useOpenProjectMutation,
  useRecentProjectsQuery,
} from '../../api/api';
import {PathField} from '../../components/PathField';
import {SubmitButton} from '../../components/SubmitButton';
import {GroupsPanel} from '../groups/GroupsPanel';
import {Field} from '../../components/Field';

export function ProjectWorkspace({hasProject}: {hasProject: boolean}) {
  return hasProject ? <GroupsPanel /> : <ProjectGate />;
}

/** Split "a, b\nc" into names. */
export function parseNames(text: string): string[] {
  return text
    .split(/[\n,]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/** A folder name for a project called `name`: path separators and characters Windows
 * forbids become "_", whitespace runs become "_". */
export function folderNameFor(name: string): string {
  return name
    .trim()
    .replace(/[\\/:*?"<>|]+/g, '_')
    .replace(/\s+/g, '_')
    .replace(/^\.+/, '');
}

export function joinPath(folder: string, child: string): string {
  const sep = folder.includes('\\') && !folder.includes('/') ? '\\' : '/';
  return folder.endsWith(sep) ? folder + child : folder + sep + child;
}

function ProjectGate() {
  const {t} = useTranslation();
  const recents = useRecentProjectsQuery();
  const userState = useGetUserStateQuery();
  const [openProject, opening] = useOpenProjectMutation();
  const [createProject, creating] = useCreateProjectMutation();
  const [openPath, setOpenPath] = useState('');
  const [location, setLocation] = useState('');
  const [name, setName] = useState('');
  const [keypoints, setKeypoints] = useState('');

  // Start new projects where the last one was made (user state, 01 §Remembered state).
  const lastProjects = userState.data?.last_dirs?.projects;
  useEffect(() => {
    if (lastProjects) setLocation((current) => current || lastProjects);
  }, [lastProjects]);

  const entries: BrowserEntry[] = (recents.data ?? []).map((r) => ({
    id: r.path,
    name: r.path.split(/[\\/]/).filter(Boolean).pop() ?? r.path,
    path: r.path,
    status: r.exists ? undefined : {label: t('projects.missing'), tone: 'warning'},
  }));

  const folder = folderNameFor(name);
  const target = location.trim() && folder ? joinPath(location.trim(), folder) : null;
  const openReason = openPath.trim() ? null : t('projects.needPath');
  const createReason = !name.trim() ? t('projects.needName') : !location.trim() ? t('projects.needLocation') : null;

  const submitOpen = (e: FormEvent) => {
    e.preventDefault();
    if (!openReason) void openProject({openProjectRequest: {path: openPath.trim()}});
  };
  const submitCreate = (e: FormEvent) => {
    e.preventDefault();
    if (createReason || !target) return;
    void createProject({createProjectRequest: {path: target, name: name.trim(), keypoint_names: parseNames(keypoints)}});
  };
  const error = apiErrorMessage(opening.error) ?? apiErrorMessage(creating.error);

  return (
    <div className="sc-gate">
      <RecordingBrowser
        title={t('projects.recent')}
        entries={entries}
        selectedId={null}
        loading={recents.isLoading}
        emptyMessage={t('projects.noRecent')}
        busyId={opening.isLoading ? opening.originalArgs?.openProjectRequest.path : undefined}
        onSelect={(path) => void openProject({openProjectRequest: {path}})}
      />
      <div className="sc-gate-forms">
        <form className="sc-card" onSubmit={submitOpen}>
          <h2 className="sc-title">{t('projects.openTitle')}</h2>
          <div className="sc-settings">
            <PathField
              label={t('projects.path')}
              info={t('projects.info.path')}
              value={openPath}
              onChange={setOpenPath}
              mode="project"
              remember="projects"
              pickerTitle={t('projects.openTitle')}
              placeholder={t('projects.pathHint')}
            />
          </div>
          <div className="sc-dialog-footer">
            <SubmitButton text={opening.isLoading ? t('projects.opening') : t('projects.open')} disabledReason={openReason} busy={opening.isLoading} />
          </div>
        </form>
        <form className="sc-card" onSubmit={submitCreate}>
          <h2 className="sc-title">{t('projects.createTitle')}</h2>
          <div className="sc-settings">
            <Field label={t('projects.name')} info={t('projects.info.name')}>
              <input className="setting-text-input" value={name} onChange={(e) => setName(e.target.value)} />
            </Field>
            <PathField
              label={t('projects.location')}
              info={t('projects.info.location')}
              value={location}
              onChange={setLocation}
              mode="folder"
              remember="projects"
              pickerTitle={t('projects.locationTitle')}
              placeholder={t('projects.locationHint')}
            />
            {target && <p className="settings-note">{t('projects.willCreate')} <span className="sc-mono">{target}</span></p>}
            <Field label={t('projects.keypoints')} info={t('projects.info.keypoints')}>
              <textarea className="setting-text-input" rows={3} value={keypoints} onChange={(e) => setKeypoints(e.target.value)} placeholder={t('projects.keypointsHint')} />
            </Field>
          </div>
          <div className="sc-dialog-footer">
            <SubmitButton text={creating.isLoading ? t('projects.creating') : t('projects.create')} disabledReason={createReason} busy={creating.isLoading} />
          </div>
        </form>
        {error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: error})}</p>}
      </div>
    </div>
  );
}
