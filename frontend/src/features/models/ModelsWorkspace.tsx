/** Models workspace (07): the project's models, each a DLC project of its own in `models/`,
 * with their runs grouped by snapshot (iteration); a run's live page; the backend env line.
 *
 * Routes: `/models`, `/models/:modelId`, `/models/:modelId/:runId`. A new run goes into the
 * model being viewed (a new shuffle); a new model is for separate development. */
import {ButtonSm, SettingSelectInput} from '@freemocap/ui';
import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import {Link, Navigate, useNavigate, useParams} from 'react-router-dom';
import {
  apiErrorMessage,
  useCreateModelMutation,
  useListBackendsQuery,
  useListModelsQuery,
  useRenameModelMutation,
  type EnvStatus,
  type ModelInfo,
  type ModelRun,
} from '../../api/api';
import {useLiveTopics} from '../../app/LiveContext';
import {Field} from '../../components/Field';
import {SubmitButton} from '../../components/SubmitButton';
import {EnvDialog, EnvStatusLine} from './BackendEnv';
import {Dialog} from './Dialog';
import {RunView} from './RunView';
import {TrainDialog} from './TrainDialog';
import {formatPx, isActive} from './format';
import {Button} from '../../components/Button';

export function ModelsWorkspace() {
  const {t} = useTranslation();
  useLiveTopics(['runs', 'backends']);
  const {modelId, runId} = useParams();
  const navigate = useNavigate();
  const models = useListModelsQuery();
  const backends = useListBackendsQuery();
  const [envOpen, setEnvOpen] = useState<string | null>(null);
  const [training, setTraining] = useState<{modelId: string | null} | null>(null);
  const [creating, setCreating] = useState(false);

  const list = models.data ?? [];
  const selected = list.find((m) => m.model_id === modelId) ?? null;
  // Default: the most recently used model (the list comes newest first).
  if (!modelId && list[0]) return <Navigate to={`/models/${list[0].model_id}`} replace />;
  if (modelId && models.data && !selected) return <Navigate to="/models" replace />;
  const envs = backends.data ?? [];
  const envFor = (backend: string) => envs.find((e) => e.name === backend);
  const shownEnv = envOpen ? envFor(envOpen) : undefined;

  return (
    <div className="sc-models">
      <aside className="sc-models-list" aria-label={t('models.listLabel')}>
        <div className="sc-page-header">
          <h2 className="sc-title">{t('models.title')}</h2>
          <span className="sc-spacer" />
          <Button variant="secondary" onClick={() => setCreating(true)}>{t('models.new')}</Button>
        </div>
        {models.isError && <p className="sc-notice sc-notice-danger">{apiErrorMessage(models.error)}</p>}
        {models.data && !list.length && <p className="sc-help">{t('models.none')}</p>}
        <ul className="sc-model-items">
          {list.map((m) => (
            <li key={m.model_id}>
              <Link to={`/models/${m.model_id}`} className="sc-model-item" aria-current={m.model_id === modelId ? 'page' : undefined}>
                <span className="sc-model-name sc-ellipsis">{m.name}</span>
                <span className="sc-muted">{t('models.summary', {count: m.runs.length, keypoints: m.keypoints.length})}</span>
                {bestTest(m) !== null && <span className="sc-muted tabular">{t('models.best', {px: formatPx(bestTest(m))})}</span>}
              </Link>
            </li>
          ))}
        </ul>
        <div className="sc-models-envs">
          {envs.map((env) => <EnvStatusLine key={env.name} env={env} onManage={() => setEnvOpen(env.name)} />)}
        </div>
      </aside>
      <section className="sc-models-main">
        {runId && selected ? (
          <RunView runId={runId} backTo={`/models/${selected.model_id}`} />
        ) : selected ? (
          <ModelDetail model={selected} env={envFor(selected.backend)} onTrain={() => setTraining({modelId: selected.model_id})} />
        ) : (
          models.data && (
            <div className="sc-page">
              <p className="sc-help">{t('models.intro')}</p>
              <div className="sc-row">
                <ButtonSm text={t('models.trainFirst')} className="primary accent" onClick={() => setTraining({modelId: null})} />
              </div>
            </div>
          )
        )}
      </section>
      {shownEnv && <EnvDialog env={shownEnv} onClose={() => setEnvOpen(null)} />}
      {training && (
        <TrainDialog
          initialModelId={training.modelId}
          models={list}
          envs={envs}
          onManageEnv={(name) => setEnvOpen(name)}
          onClose={() => setTraining(null)}
          onStarted={(model, run) => {
            setTraining(null);
            navigate(`/models/${model}/${run}`);
          }}
        />
      )}
      {creating && <NewModelDialog onClose={() => setCreating(false)} onCreated={(id) => { setCreating(false); navigate(`/models/${id}`); }} />}
    </div>
  );
}

function bestTest(m: ModelInfo): number | null {
  const values = m.runs.map((r) => r.test_rmse_px).filter((v): v is number => v != null);
  return values.length ? Math.min(...values) : null;
}

function ModelDetail({model, env, onTrain}: {model: ModelInfo; env: EnvStatus | undefined; onTrain: () => void}) {
  const {t} = useTranslation();
  const [rename, renaming] = useRenameModelMutation();
  const [editing, setEditing] = useState<string | null>(null);
  const snapshotOf = new Map(model.iterations.map((i) => [i.iteration as number, i.snapshot_id as string]));
  const byIteration = new Map<number, ModelRun[]>();
  for (const r of model.runs) {
    const key = r.iteration ?? -1;
    byIteration.set(key, [...(byIteration.get(key) ?? []), r]);
  }
  const iterations = [...byIteration.keys()].sort((a, b) => b - a);
  const save = () => {
    if (editing !== null && editing.trim() && editing !== model.name) {
      void rename({modelId: model.model_id, renameModelRequest: {name: editing.trim()}});
    }
    setEditing(null);
  };

  return (
    <div className="sc-page">
      <div className="sc-page-header">
        {editing !== null ? (
          <input className="setting-text-input sc-control-compact sc-title-input" autoFocus value={editing} aria-label={t('models.rename')}
            onChange={(e) => setEditing(e.target.value)} onBlur={save}
            onKeyDown={(e) => { if (e.key === 'Enter') save(); if (e.key === 'Escape') setEditing(null); }} />
        ) : (
          <h2 className="sc-title">{model.name}</h2>
        )}
        {editing === null && (
          <Button disabled={renaming.isLoading} onClick={() => setEditing(model.name)}>{t('models.rename')}</Button>
        )}
        <span className="sc-spacer" />
        <ButtonSm text={t('models.trainHere')} buttonType="secondary" onClick={onTrain} />
      </div>
      <dl className="sc-facts">
        <dt>{t('models.backend')}</dt>
        <dd>{env?.display_name ?? model.backend}</dd>
        <dt>{t('models.keypoints')}</dt>
        <dd>{model.keypoints.join(', ')}</dd>
        <dt>{t('models.folder')}</dt>
        <dd className="sc-mono sc-ellipsis" title={model.path}>{model.path}</dd>
      </dl>
      {!model.runs.length && <p className="sc-help">{t('models.noRuns')}</p>}
      {iterations.map((it) => (
        <div key={it} className="sc-card">
          <div className="sc-row">
            <strong className="sc-strong">{it >= 0 ? t('models.iteration', {n: it}) : t('models.notStaged')}</strong>
            {snapshotOf.get(it) && <span className="sc-muted sc-mono">{snapshotOf.get(it)}</span>}
          </div>
          <table className="sc-table">
            <thead>
              <tr>
                <th scope="col">{t('models.cols.shuffle')}</th>
                <th scope="col">{t('models.cols.run')}</th>
                <th scope="col">{t('models.cols.state')}</th>
                <th scope="col">{t('models.cols.net')}</th>
                <th scope="col" className="sc-num">{t('models.cols.epochs')}</th>
                <th scope="col" className="sc-num">{t('models.cols.test')}</th>
                <th scope="col" className="sc-num">{t('models.cols.train')}</th>
                <th scope="col">{t('models.cols.started')}</th>
              </tr>
            </thead>
            <tbody>
              {byIteration.get(it)!.map((r) => (
                <tr key={r.run_id}>
                  <td className="tabular">{r.shuffle ?? '—'}</td>
                  <td><Link to={`/models/${model.model_id}/${r.run_id}`}>{r.name}</Link></td>
                  <td className={`sc-run-${r.state}`}>{t(`models.state.${r.state}`)}{isActive(r.state) && '…'}</td>
                  <td className="sc-mono">{r.net_type ?? '—'}</td>
                  <td className="sc-num tabular">{r.epochs ?? '—'}</td>
                  <td className="sc-num tabular">{formatPx(r.test_rmse_px)}</td>
                  <td className="sc-num tabular">{formatPx(r.train_rmse_px)}</td>
                  <td className="tabular">{new Date(r.created_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  );
}

function NewModelDialog({onClose, onCreated}: {onClose: () => void; onCreated: (modelId: string) => void}) {
  const {t} = useTranslation();
  const backends = useListBackendsQuery();
  const [name, setName] = useState('');
  const [backend, setBackend] = useState('dlc');
  const [create, creating] = useCreateModelMutation();
  const submit = () =>
    void create({createModelRequest: {name: name.trim(), backend}})
      .unwrap()
      .then((m) => onCreated(m.model_id))
      .catch(() => undefined);
  return (
    <Dialog title={t('models.newTitle')} onClose={onClose}>
      <form className="sc-dialog-body" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <p className="sc-help">{t('models.newHelp')}</p>
        <p className="sc-help">{t('models.keypointsFixed')}</p>
        <div className="sc-settings">
          <Field label={t('models.name')} info={t('models.trainDialog.info.name')}>
            <input className="setting-text-input" value={name} autoFocus onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label={t('models.backend')} info={t('models.trainDialog.info.backend')}>
            <SettingSelectInput label={t('models.backend')} value={backend}
              options={(backends.data ?? []).map((b) => ({value: b.name, label: b.display_name}))} onChange={setBackend} />
          </Field>
        </div>
        {creating.error && <p className="sc-notice sc-notice-danger">{apiErrorMessage(creating.error)}</p>}
        <div className="sc-dialog-footer">
          <Button onClick={onClose}>{t('common.cancel')}</Button>
          <SubmitButton text={t('models.create')} busy={creating.isLoading} disabledReason={name.trim() ? null : t('models.needName')} />
        </div>
      </form>
    </Dialog>
  );
}
