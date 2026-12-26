/** Reprojection QA for a calibrated group (05 §QA uses): how well the labels agree with the
 * calibration (the median error: high everywhere means the calibration or the camera
 * assignment is wrong), per-keypoint errors, the worst labels (each a link to it), and the
 * project's error threshold. */
import {useEffect, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {useNavigate} from 'react-router-dom';
import {
  apiErrorMessage,
  useGetProjectQuery,
  useGetReprojectionQaQuery,
  useGetSkeletonQuery,
  usePatchProjectMutation,
  type GroupSummary,
} from '../../api/api';
import {viewLabel} from '../labeling/views/FrameView';
import {ErrorDistribution} from './ErrorDistribution';
import {Button} from '../../components/Button';
import {Field} from '../../components/Field';

const SHOWN = 8;

export function ReprojectionQA({group}: {group: GroupSummary}) {
  const {t} = useTranslation();
  const groupId = group.group.group_id!;
  const qa = useGetReprojectionQaQuery({groupId, limit: 50});
  const skeleton = useGetSkeletonQuery();
  const navigate = useNavigate();
  const [all, setAll] = useState(false);
  const names = new Map((skeleton.data?.keypoints ?? []).map((k) => [k.keypoint_id, k.name]));
  const videos = new Map(group.videos.map((v) => [v.video_id!, v]));
  const data = qa.data;

  const open = (videoId: string, shared: number) => void navigate(`/label/${groupId}?frame=${shared}&video=${encodeURIComponent(videoId)}`);
  const health = data?.median_error_px == null ? 'none' : data.median_error_px > data.threshold_px ? 'bad' : data.median_error_px > data.threshold_px / 2 ? 'fair' : 'good';
  const outliers = data ? (all ? data.outliers : data.outliers.slice(0, SHOWN)) : [];

  return (
    <section className="sc-reprojection-qa" aria-label={t('calibration.qa.title')}>
      <h3 className="sc-rail-title">{t('calibration.qa.title')}</h3>
      <ThresholdField />
      {qa.isError && <p className="sc-notice sc-notice-danger">{apiErrorMessage(qa.error)}</p>}
      {data && data.median_error_px == null && <p className="sc-muted">{t('calibration.qa.none')}</p>}
      {data && data.median_error_px != null && (
        <>
          <p className={`sc-calibration-health is-${health}`} data-health={health} data-median={data.median_error_px.toFixed(3)}>
            {t('calibration.qa.median', {value: data.median_error_px.toFixed(2)})}{' '}
            <span className="sc-muted">{t('calibration.qa.counts', {labels: data.labels, points: data.points, moments: data.moments})}</span>
          </p>
          {health === 'bad' && <p className="sc-notice sc-notice-warning">{t('calibration.qa.mismatch')}</p>}
          <ErrorDistribution stats={data.by_keypoint} names={names} threshold={data.threshold_px} maxPx={data.histogram_max_px} />
          <details className="sc-qa-table">
            <summary>{t('calibration.qa.dist.table')}</summary>
          <table className="sc-mini-table tabular sc-qa-keypoints">
            <thead>
              <tr>
                <th scope="col">{t('calibration.qa.keypoint')}</th>
                <th scope="col">{t('calibration.qa.points')}</th>
                <th scope="col">{t('calibration.qa.medianCol')}</th>
                <th scope="col">{t('calibration.qa.p95')}</th>
                <th scope="col">{t('calibration.qa.max')}</th>
              </tr>
            </thead>
            <tbody>
              {data.by_keypoint.map((k) => (
                <tr key={k.keypoint_id} data-keypoint={k.keypoint_id}>
                  <th scope="row">{names.get(k.keypoint_id) ?? k.keypoint_id}</th>
                  <td>{k.count}</td>
                  <td>{k.median_px.toFixed(1)}</td>
                  <td>{k.p95_px.toFixed(1)}</td>
                  <td className={k.max_px > data.threshold_px ? 'is-over' : undefined}>{k.max_px.toFixed(1)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </details>
          {data.over_threshold === 0 ? (
            <p className="sc-muted" data-testid="qa-outliers-none">{t('calibration.qa.noOutliers', {value: data.threshold_px})}</p>
          ) : (
            <>
              <p>{t('calibration.qa.outliers', {count: data.over_threshold, value: data.threshold_px})}</p>
              <ul className="sc-qa-outliers">
                {outliers.map((e) => {
                  const video = videos.get(e.video_id);
                  return (
                    <li key={`${e.video_id}:${e.frame_index}:${e.keypoint_id}`} data-video={e.video_id} data-frame={e.frame_index} data-keypoint={e.keypoint_id}>
                      <Button onClick={() => open(e.video_id, e.shared_index)}>
                        {t('calibration.qa.outlier', {
                          view: video ? viewLabel(video) : e.video_id,
                          frame: e.frame_index,
                          keypoint: names.get(e.keypoint_id) ?? e.keypoint_id,
                        })}
                      </Button>{' '}
                      <span className="tabular">{t('calibration.px', {value: e.error_px.toFixed(1)})}</span>
                      {e.suspect && <span className="sc-qa-suspect" title={t('label.errorSuspect')}> ⚠ {t('calibration.qa.suspect')}</span>}
                    </li>
                  );
                })}
              </ul>
              {data.outliers.length > SHOWN && (
                <Button onClick={() => setAll((a) => !a)}>
                  {all ? t('calibration.qa.fewer') : t('calibration.qa.more', {count: data.outliers.length - SHOWN})}
                </Button>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}

/** The project's reprojection-error threshold (a project setting, not per group). */
export function ThresholdField() {
  const {t} = useTranslation();
  const project = useGetProjectQuery();
  const [patch, patching] = usePatchProjectMutation();
  const stored = project.data?.settings.reprojection_threshold_px ?? 5;
  const [value, setValue] = useState(String(stored));
  useEffect(() => setValue(String(stored)), [stored]);
  const parsed = Number(value);
  const valid = value.trim() !== '' && Number.isFinite(parsed) && parsed > 0;
  const save = () => {
    if (!project.data || !valid || parsed === stored) return;
    void patch({patchProjectRequest: {settings: {...project.data.settings, reprojection_threshold_px: parsed}}});
  };
  return (
    <form
      className="sc-threshold"
      onSubmit={(e) => {
        e.preventDefault();
        save();
      }}
    >
      <Field label={t('calibration.qa.threshold')} info={t('calibration.qa.thresholdHelp')}>
        <span className="sc-threshold-input">
          <input
            className="setting-text-input"
            aria-label={t('calibration.qa.threshold')}
            type="number"
            min={0.1}
            step="any"
            inputMode="decimal"
            value={value}
            aria-invalid={!valid}
            disabled={patching.isLoading || !project.data}
            onChange={(e) => setValue(e.target.value)}
            onBlur={save}
          />
          px
        </span>
      </Field>
      {patching.isError && <p className="sc-notice sc-notice-danger">{apiErrorMessage(patching.error)}</p>}
    </form>
  );
}
