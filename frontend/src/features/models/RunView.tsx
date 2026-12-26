/** One run (07 §Monitoring): state, progress, live metric charts, warnings, our evaluation per
 * split and keypoint, checkpoints, the worker log tail, Cancel. Metrics arrive as `run.metric`
 * events appended to the cache (`live.ts`); a reload fetches them all again. */
import type {MetricSeries} from '@freemocap/client';
import {ButtonSm, MetricSeriesChart, RunActivity, StatisticsTable, type StatisticsRow} from '@freemocap/ui';
import {useEffect, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {LinkButton} from '../../components/Button';
import {
  apiErrorMessage,
  useCancelRunMutation,
  useGetRunLogQuery,
  useGetRunMetricsQuery,
  useGetRunQuery,
  type MetricPoint,
  type RunRecord,
} from '../../api/api';
import {ExportPredictionsButton} from '../inference/ExportPredictions';
import {useLiveTopics} from '../../app/LiveContext';
import {formatPx, isActive} from './format';

const SPLIT_ORDER = ['train', 'val', 'test'];
const NAME_ORDER = ['loss', 'rmse_px', 'rmse_px_pcutoff', 'map', 'mar'];
const COLORS: Record<string, string> = {train: 'var(--color-info)', val: 'var(--color-warning)', test: 'var(--color-success)'};

export function RunView({runId, backTo}: {runId: string; backTo: string}) {
  const {t} = useTranslation();
  useLiveTopics([`run:${runId}`]);
  const run = useGetRunQuery({runId});
  const record = run.data;
  const active = isActive(record?.state);
  const metrics = useGetRunMetricsQuery({runId});
  const log = useGetRunLogQuery({runId, lines: 200}, {pollingInterval: active ? 3000 : 0});
  const [cancel, cancelling] = useCancelRunMutation();
  const now = useNow(active);

  if (run.isError) return <div className="sc-page"><p className="sc-notice sc-notice-danger">{apiErrorMessage(run.error)}</p></div>;
  if (!record) return null;

  const started = record.started_at ? Date.parse(record.started_at) : null;
  const ended = record.finished_at ? Date.parse(record.finished_at) : now;
  const epochs = Number(record.config.epochs) || undefined;
  const epoch = lastEpoch(metrics.data ?? []);

  return (
    <div className="sc-page">
      <div className="sc-page-header">
        <LinkButton to={backTo}>{t('models.run.back')}</LinkButton>
        <h2 className="sc-title sc-ellipsis">{record.name}</h2>
        <span className={`sc-run-${record.state}`}>{t(`models.state.${record.state}`)}</span>
        <span className="sc-spacer" />
        {record.state === 'succeeded' && <ExportPredictionsButton runId={runId} variant="secondary" />}
        {active && (
          <ButtonSm text={t('models.run.cancel')} buttonType="secondary" disabled={cancelling.isLoading}
            onClick={() => void cancel({runId})} />
        )}
      </div>
      {active && (
        <RunActivity
          stage={record.message || t(`models.state.${record.state}`)}
          active
          elapsedSeconds={started ? (now - started) / 1000 : 0}
          completed={epoch ?? undefined}
          total={epochs}
          unit={t('models.run.epochs')}
        />
      )}
      <dl className="sc-facts sc-facts-wide">
        <dt>{t('models.run.where')}</dt>
        <dd>{t('models.run.whereValue', {model: record.model_id ?? '—', iteration: record.iteration ?? '—', shuffle: record.shuffle ?? '—'})}</dd>
        <dt>{t('models.run.snapshot')}</dt>
        <dd className="sc-mono">{record.snapshot_id}</dd>
        <dt>{t('models.run.device')}</dt>
        <dd>{record.device ?? '—'}</dd>
        <dt>{t('models.run.settings')}</dt>
        <dd className="sc-mono">{settingsSummary(record)}</dd>
        {started && (
          <>
            <dt>{t('models.run.duration')}</dt>
            <dd className="tabular">{formatDuration((ended - started) / 1000)}</dd>
          </>
        )}
      </dl>
      {record.error && (
        <div className="sc-notice sc-notice-danger">
          <strong>{record.error.message}</strong>
          {record.error.log_tail && record.error.log_tail.length > 0 && <pre className="sc-log">{record.error.log_tail.join('\n')}</pre>}
        </div>
      )}
      {(record.warnings ?? []).map((w) => (
        <p key={w.code + (w.step ?? '') + w.message} className={`sc-notice ${w.severity === 'error' ? 'sc-notice-danger' : 'sc-notice-warning'}`}>
          {w.step != null && <span className="tabular">{t('models.run.atEpoch', {n: w.step})} </span>}
          {w.message}{w.suggestion && <span className="sc-muted"> {w.suggestion}</span>}
        </p>
      ))}

      <Evaluation record={record} />
      <Charts points={metrics.data ?? []} />

      {(record.checkpoints ?? []).length > 0 && (
        <div className="sc-card">
          <strong className="sc-strong">{t('models.run.checkpoints')}</strong>
          <ul className="sc-plain-list sc-mono">
            {record.checkpoints!.map((c) => (
              <li key={c.path} title={c.path}>
                {c.path.split(/[\\/]/).at(-1)}{c.best && <span className="sc-badge-pill">{t('models.run.best')}</span>}
                {record.evaluation?.checkpoint === c.path && <span className="sc-badge-pill">{t('models.run.evaluated')}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
      <details className="settings-disclosure" open={active}>
        <summary>{t('models.run.log')}</summary>
        <pre className="sc-log">{(log.data ?? []).join('\n')}</pre>
      </details>
    </div>
  );
}

function Evaluation({record}: {record: RunRecord}) {
  const {t} = useTranslation();
  const ev = record.evaluation;
  if (!ev) return null;
  const splits = SPLIT_ORDER.filter((s) => ev.splits[s]);
  const at = (s: string) => ev.splits[s]!;
  const columns = splits.map((s) => ({id: s, label: t(`models.split.${s}`)}));
  const row = (id: string, label: string, unit: string, value: (s: string) => number | null | undefined, precision = 2): StatisticsRow => ({
    id, label, unit, precision, values: Object.fromEntries(splits.map((s) => [s, value(s)])),
  });
  const first = splits[0] ? ev.splits[splits[0]] : undefined;
  const pcks = Object.keys(first?.pck ?? {});
  const keypoints = first?.keypoints.map((k) => k.name) ?? [];
  const rows: StatisticsRow[] = [
    row('images', t('models.eval.images'), '', (s) => at(s).images, 0),
    row('rmse', t('models.eval.rmse'), 'px', (s) => at(s).rmse_px),
    row('median', t('models.eval.median'), 'px', (s) => at(s).median_px),
    ...pcks.map((k) => row(`pck-${k}`, t('models.eval.pck', {px: k.replace('px', '')}), '%', (s) => pct(at(s).pck[k]), 0)),
    ...keypoints.map((name) => row(`kp-${name}`, t('models.eval.keypointRmse', {name}), 'px',
      (s) => at(s).keypoints.find((k) => k.name === name)?.rmse_px)),
  ];
  return (
    <div className="sc-card">
      <strong className="sc-strong">
        {t('models.eval.title', {test: formatPx(ev.splits.test?.rmse_px), train: formatPx(ev.splits.train?.rmse_px)})}
      </strong>
      <p className="sc-help">{t('models.eval.help')}</p>
      <StatisticsTable caption={t('models.eval.caption')} columns={columns} rows={rows} />
      {(ev.missing_predictions ?? 0) > 0 && <p className="sc-notice sc-notice-warning">{t('models.eval.missing', {count: ev.missing_predictions})}</p>}
    </div>
  );
}

function pct(v: number | null | undefined): number | null {
  return v == null ? null : v * 100;
}

/** One chart per metric and split, in a fixed order; NaN points left out (they're warnings). */
function Charts({points}: {points: MetricPoint[]}) {
  const {t} = useTranslation();
  const series = new Map<string, MetricSeries>();
  for (const p of points) {
    if (p.value == null || !Number.isFinite(p.value) || p.step == null) continue;
    const id = `${p.split}:${p.name}`;
    let s = series.get(id);
    if (!s) {
      s = {
        operation_id: 'train',
        id,
        label: t('models.metric.label', {split: t(`models.split.${p.split}`), name: t(`models.metric.${p.name}`, {defaultValue: p.name})}),
        step_label: t('models.run.epoch'),
        unit: t(`models.metric.unit.${p.name}`, {defaultValue: p.name}),
        points: [],
        omitted_points: 0,
      };
      series.set(id, s);
    }
    const last = s.points.at(-1);
    if (last && last.step >= p.step) s.points[s.points.length - 1] = {step: p.step, value: p.value};
    else s.points.push({step: p.step, value: p.value});
  }
  const rank = (id: string) => {
    const n = NAME_ORDER.indexOf(nameOf(id));
    return (n < 0 ? NAME_ORDER.length : n) * 10 + SPLIT_ORDER.indexOf(splitOf(id));
  };
  const ordered = [...series.values()].sort((a, b) => rank(a.id) - rank(b.id) || a.id.localeCompare(b.id));
  if (!ordered.length) return null;
  const main = ordered.filter((s) => NAME_ORDER.includes(nameOf(s.id)));
  const more = ordered.filter((s) => !main.includes(s));
  const chart = (s: MetricSeries) => (
    <MetricSeriesChart key={s.id} series={s} color={COLORS[splitOf(s.id)]} height={170} />
  );
  return (
    <>
      <div className="sc-charts">{main.map(chart)}</div>
      {more.length > 0 && (
        <details className="settings-disclosure">
          <summary>{t('models.moreCharts')}</summary>
          <div className="sc-charts">{more.map(chart)}</div>
        </details>
      )}
    </>
  );
}

function splitOf(id: string): string {
  return id.slice(0, id.indexOf(':'));
}

function nameOf(id: string): string {
  return id.slice(id.indexOf(':') + 1);
}

function lastEpoch(points: MetricPoint[]): number | null {
  let best: number | null = null;
  for (const p of points) if (p.split === 'train' && p.step != null) best = Math.max(best ?? 0, p.step);
  return best;
}

function settingsSummary(r: RunRecord): string {
  const c = r.config;
  return Object.entries(c)
    .filter(([, v]) => v !== null && v !== undefined)
    .map(([k, v]) => `${k}=${String(v)}`)
    .join('  ');
}

function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${m} min` : m ? `${m} min ${s % 60} s` : `${s} s`;
}

function useNow(ticking: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!ticking) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [ticking]);
  return ticking ? now : Date.now();
}
