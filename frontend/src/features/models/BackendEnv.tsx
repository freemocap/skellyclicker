/** A backend's worker environment (06 §Environments): a status line on the Models page, and a
 * dialog to install, repair, check, adopt an existing env, or remove it. The env belongs to
 * this machine (`~/.skellyclicker/envs/`), not to the project. */
import {skipToken} from '@reduxjs/toolkit/query';
import {ButtonSm} from '@freemocap/ui';
import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import {
  apiErrorMessage,
  useCheckBackendEnvMutation,
  useGetJobQuery,
  useInstallBackendEnvMutation,
  useRemoveBackendEnvMutation,
  useUseExistingBackendEnvMutation,
  type EnvStatus,
} from '../../api/api';
import {PathField} from '../../components/PathField';
import {SubmitButton} from '../../components/SubmitButton';
import {Dialog} from './Dialog';
import {Button} from '../../components/Button';

export function deviceName(env: EnvStatus): string | null {
  const name = env.device?.name;
  return typeof name === 'string' ? name : null;
}

/** "DeepLabCut 3.0.3 · Apple GPU (MPS) · ready", and a button to manage it. */
export function EnvStatusLine({env, onManage}: {env: EnvStatus; onManage: () => void}) {
  const {t} = useTranslation();
  const parts = [
    env.framework_version ? `${env.display_name} ${env.framework_version}` : env.display_name,
    deviceName(env),
  ].filter(Boolean);
  return (
    <div className="sc-row sc-env-line">
      <span className="sc-ellipsis" title={env.python ?? undefined}>{parts.join(' · ')}</span>
      <span className={`sc-status sc-env-${env.state}`}>{t(`models.env.state.${env.state}`)}</span>
      <Button variant="secondary" onClick={onManage}>
        {env.state === 'missing' ? t('models.env.install') : t('models.env.manage')}
      </Button>
    </div>
  );
}

export function EnvDialog({env, onClose}: {env: EnvStatus; onClose: () => void}) {
  const {t} = useTranslation();
  const [install, installing] = useInstallBackendEnvMutation();
  const [useExisting, adopting] = useUseExistingBackendEnvMutation();
  const [check, checking] = useCheckBackendEnvMutation();
  const [remove, removing] = useRemoveBackendEnvMutation();
  const [jobId, setJobId] = useState<string | null>(env.install_job_id ?? null);
  const [python, setPython] = useState('');
  const job = useGetJobQuery(jobId ? {jobId} : skipToken, {pollingInterval: 700, skipPollingIfUnfocused: false});
  const jobState = job.data?.job_id === jobId ? job.data?.state : undefined;
  const busy = env.state === 'installing' || jobState === 'queued' || jobState === 'running';
  const error =
    apiErrorMessage(installing.error ?? adopting.error ?? checking.error ?? removing.error) ??
    (jobState === 'failed' ? job.data?.error?.message ?? null : null);
  const run = (p: Promise<{job: {job_id: string}}>) =>
    void p.then((r) => setJobId(r.job.job_id)).catch(() => undefined);

  return (
    <Dialog title={t('models.env.title', {name: env.display_name})} subtitle={env.supported_versions} onClose={onClose}>
      <div className="sc-dialog-body">
        <dl className="sc-facts">
          <dt>{t('models.env.status')}</dt>
          <dd className={`sc-status sc-env-${env.state}`}>{t(`models.env.state.${env.state}`)}</dd>
          {env.framework_version && (<><dt>{t('models.env.version')}</dt><dd>{env.framework_version}</dd></>)}
          {deviceName(env) && (<><dt>{t('models.env.device')}</dt><dd>{deviceName(env)}</dd></>)}
          {env.python && (<><dt>{t('models.env.python')}</dt><dd className="sc-mono sc-ellipsis" title={env.python}>{env.python}</dd></>)}
          {env.kind && (<><dt>{t('models.env.kind')}</dt><dd>{t(`models.env.kinds.${env.kind}`)}</dd></>)}
        </dl>
        {env.error && <p className="sc-notice sc-notice-danger">{env.error}</p>}
        {(env.problems ?? []).map((p) => <p key={p} className="sc-notice sc-notice-warning">{p}</p>)}
        {busy && (
          <p className="sc-notice sc-notice-info" role="status">
            {job.data?.message || t('models.env.installing')}
          </p>
        )}
        {error && <p className="sc-notice sc-notice-danger">{error}</p>}
        <p className="sc-help">{t('models.env.help')}</p>
        <div className="sc-row">
          {env.state === 'missing' ? (
            <SubmitButton text={t('models.env.install')} disabledReason={null} busy={busy}
              onClick={() => run(install({name: env.name, installEnvRequest: {}}).unwrap())} />
          ) : (
            <>
              <SubmitButton secondary text={t('models.env.check')} disabledReason={null} busy={busy || checking.isLoading}
                onClick={() => run(check({name: env.name}).unwrap())} />
              <SubmitButton secondary text={t('models.env.repair')} disabledReason={env.kind === 'external' ? t('models.env.repairExternal') : null} busy={busy}
                onClick={() => run(install({name: env.name, installEnvRequest: {repair: true}}).unwrap())} />
              <ButtonSm text={t('models.env.remove')} buttonType="secondary" disabled={busy || removing.isLoading}
                onClick={() => void remove({name: env.name})} />
            </>
          )}
        </div>
        <details className="settings-disclosure">
          <summary>{t('models.env.useExisting')}</summary>
          <div className="sc-settings">
            <PathField label={t('models.env.pythonPath')} info={t('models.env.useExistingHelp')} value={python} onChange={setPython} mode="file" remember="envs" />
          </div>
          <div className="sc-dialog-footer">
            <SubmitButton secondary text={t('models.env.useThis')} busy={busy}
              disabledReason={python.trim() ? null : t('models.env.needPython')}
              onClick={() => run(useExisting({name: env.name, useExistingEnvRequest: {python: python.trim()}}).unwrap())} />
          </div>
        </details>
      </div>
    </Dialog>
  );
}
