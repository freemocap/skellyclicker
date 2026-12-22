/** Global job tray (10): running and recent jobs from any workspace. */
import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import {useCancelJobMutation, useHealthQuery, useListJobsQuery} from '../../api/api';

export function JobTray() {
  const {t} = useTranslation();
  const health = useHealthQuery();
  const jobs = useListJobsQuery({}, {skip: !health.data?.project});
  const [cancel] = useCancelJobMutation();
  const [open, setOpen] = useState(false);
  const active = (jobs.data ?? []).filter((j) => j.state === 'queued' || j.state === 'running');
  const recent = [...(jobs.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, 12);

  return (
    <div className="sc-jobtray">
      <button type="button" className="sc-link" aria-expanded={open} onClick={() => setOpen(!open)}>
        {t('jobs.title')}
        {active.length > 0 && <span className="sc-badge tabular">{active.length}</span>}
      </button>
      {open && (
        <div className="sc-jobtray-panel sc-card" role="dialog" aria-label={t('jobs.title')}>
          {recent.length === 0 && <p className="sc-muted">{t('jobs.none')}</p>}
          <ul>
            {recent.map((j) => (
              <li key={j.job_id} className="sc-job">
                <span className="sc-mono">{j.kind}</span>
                <span className={`sc-status sc-job-${j.state}`}>{j.state}</span>
                {j.progress != null && j.state === 'running' && <progress max={1} value={j.progress} />}
                <span className="sc-muted sc-ellipsis" title={j.error?.message ?? j.message}>{j.error?.message ?? j.message}</span>
                {(j.state === 'queued' || j.state === 'running') && (
                  <button type="button" className="sc-link" onClick={() => void cancel({jobId: j.job_id})}>{t('jobs.cancel')}</button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
