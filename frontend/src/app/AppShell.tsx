/** App shell (10 §App structure): header, workspace tabs, the workspace, bottom log panel. */
import {ConnectionState} from '@freemocap/client';
import {BottomLogPanel, ServerConnectionStatus, WorkspaceTabs, type WorkspaceTab} from '@freemocap/ui';
import {useEffect, useRef, useState, type ReactNode} from 'react';
import {useTranslation} from 'react-i18next';
import {Navigate, Route, Routes, useLocation, useNavigate} from 'react-router-dom';
import {useCloseProjectMutation, useGetProjectQuery, useGetUserSettingsQuery, useGetUserStateQuery, useHealthQuery} from '../api/api';
import {JobTray} from '../features/jobs/JobTray';
import {DatasetsWorkspace} from '../features/datasets/DatasetsWorkspace';
import {LabelWorkspace} from '../features/labeling/LabelWorkspace';
import {ModelsWorkspace} from '../features/models/ModelsWorkspace';
import {ProjectWorkspace} from '../features/projects/ProjectWorkspace';
import {AuthorPrompt} from '../features/settings/AuthorPrompt';
import {SettingsWorkspace} from '../features/settings/SettingsWorkspace';
import {backendOrigin} from './backend';
import {useLive} from './LiveContext';
import {useAppSelector} from './store';

const TABS = ['project', 'label', 'datasets', 'models', 'settings'] as const;

export function AppShell() {
  const {t} = useTranslation();
  const live = useLive();
  const navigate = useNavigate();
  const location = useLocation();
  const connection = useAppSelector((s) => s.live.connection);
  // Polling notices the backend starting, and a project opened or closed by another client.
  const health = useHealthQuery(undefined, {pollingInterval: 2000, skipPollingIfUnfocused: true});
  const hasProject = !!health.data?.project;
  const project = useGetProjectQuery(undefined, {skip: !hasProject});
  // `data` outlives a closed project (it is the last successful result); trust health.
  const projectName = hasProject ? project.currentData?.name : undefined;
  const settings = useGetUserSettingsQuery(undefined, {skip: !health.data});
  const [closeProject] = useCloseProjectMutation();
  // "Who's labeling?": asked once while no author is set; the header button reopens it.
  const userState = useGetUserStateQuery(undefined, {skip: !health.data});
  const [authorOpen, setAuthorOpen] = useState(false);
  const askAuthor = !!settings.data && !settings.data.author && userState.data?.author_asked === false;

  const current = TABS.find((tab) => location.pathname.startsWith(`/${tab}`)) ?? 'project';
  // Each tab returns to where it was in this project (e.g. Label keeps its group and frame).
  type Tab = (typeof TABS)[number];
  const projectKey = health.data?.project ?? '';
  const lastLocation = useRef<Record<string, Partial<Record<Tab, string>>>>({});
  useEffect(() => {
    (lastLocation.current[projectKey] ??= {})[current] = location.pathname + location.search;
  }, [projectKey, current, location.pathname, location.search]);
  // Workspaces that need an open project: wait for health, then send to Project if none.
  const needsProject = (element: ReactNode) =>
    !health.data ? null : hasProject ? element : <Navigate to="/project" replace />;
  const tabs: WorkspaceTab[] = TABS.map((id) => ({id, label: t(`app.tabs.${id}`), panelId: `workspace-${id}`}));

  return (
    <div className="sc-app">
      <header className="sc-header">
        <span className="sc-brand">{t('app.name')}</span>
        <span className="sc-project-name" title={health.data?.project ?? undefined}>
          {hasProject ? (projectName ?? '') : t('app.noProject')}
        </span>
        {hasProject && (
          <button type="button" className="sc-link" onClick={() => {
              navigate('/project');
              void closeProject();
            }}>
            {t('app.closeProject')}
          </button>
        )}
        <span className="sc-spacer" />
        <button type="button" className="sc-link sc-author-button" onClick={() => setAuthorOpen(true)}>
          {settings.data?.author ? t('app.author', {author: settings.data.author}) : t('app.authorUnset')}
        </button>
        <JobTray />
        <ServerConnectionStatus
          state={connection as ConnectionState}
          endpoint={backendOrigin()}
          httpStatus={health.isError ? 'unavailable' : health.data ? 'available' : 'checking'}
          onReconnect={() => live.transport.connect()}
          onDisconnect={() => live.transport.disconnect()}
        />
      </header>
      {(authorOpen || askAuthor) && <AuthorPrompt onClose={() => setAuthorOpen(false)} />}
      <WorkspaceTabs tabs={tabs} value={current} onChange={(id) => navigate(lastLocation.current[projectKey]?.[id as Tab] ?? `/${id}`)} label={t('app.workspaces')} />
      <main className="sc-main" id={`workspace-${current}`} role="tabpanel">
        {health.isError && !health.data ? (
          <p className="sc-notice sc-notice-danger">{t('app.backendUnavailable', {endpoint: backendOrigin()})}</p>
        ) : (
          <Routes>
            <Route path="/" element={<Navigate to="/project" replace />} />
            <Route path="/project" element={<ProjectWorkspace hasProject={hasProject} />} />
            <Route path="/label" element={needsProject(<LabelWorkspace />)} />
            <Route path="/label/:groupId" element={needsProject(<LabelWorkspace />)} />
            <Route path="/datasets" element={needsProject(<DatasetsWorkspace />)} />
            <Route path="/datasets/:snapshotId" element={needsProject(<DatasetsWorkspace />)} />
            <Route path="/models" element={needsProject(<ModelsWorkspace />)} />
            <Route path="/models/:modelId" element={needsProject(<ModelsWorkspace />)} />
            <Route path="/models/:modelId/:runId" element={needsProject(<ModelsWorkspace />)} />
            <Route path="/settings" element={<SettingsWorkspace />} />
            <Route path="*" element={<Navigate to="/project" replace />} />
          </Routes>
        )}
      </main>
      <BottomLogPanel store={live.logs} title={t('app.logs')} initialHeight={160} />
    </div>
  );
}
