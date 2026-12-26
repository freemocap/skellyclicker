/** A synchronized group's calibration (05 §Calibration import, §Camera ↔ video matching).
 *
 * Import a FreeMoCap or anipose TOML; cameras match videos by name. Each view shows its camera
 * and state; any camera can be chosen by hand, and a uniform rescale (video smaller or larger
 * than the calibration, same aspect) has to be confirmed. "Test assignments" scores every
 * assignment by how well the group's labels triangulate and offers the best one. */
import {AnchoredInfo, ButtonSm} from '@freemocap/ui';
import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import {
  apiErrorMessage,
  useDeleteCalibrationMutation,
  useGetCalibrationQuery,
  useImportCalibrationMutation,
  useSetCalibrationAssignmentMutation,
  useTestCalibrationAssignmentMutation,
  type AssignmentCandidate,
  type CalibrationInfo,
  type CameraModel,
  type GroupSummary,
  type MatchTestResponse,
  type Video,
} from '../../api/api';
import {PathField} from '../../components/PathField';
import {SubmitButton} from '../../components/SubmitButton';
import {Dialog} from '../models/Dialog';
import {viewLabel} from '../labeling/views/FrameView';
import {ReprojectionQA} from './ReprojectionQA';
import {Select} from '../../components/Select';
import {Button} from '../../components/Button';
import {Checkbox} from '../../components/Checkbox';

const NONE = '';

/** The factor if `video` is `calibrated` scaled uniformly (within half a pixel), as the backend. */
export function uniformScale(calibrated: readonly number[], video: readonly number[]): number | null {
  const [cw = 0, ch = 0] = calibrated;
  const [vw = 0, vh = 0] = video;
  if (!(cw > 0)) return null;
  const s = vw / cw;
  return Math.abs(ch * s - vh) <= 0.5 + 1e-9 ? s : null;
}

export function CalibrationDialog({group, onClose}: {group: GroupSummary; onClose: () => void}) {
  const {t} = useTranslation();
  const groupId = group.group.group_id!;
  const calibration = useGetCalibrationQuery({groupId});
  const info = calibration.data ?? null;
  return (
    <Dialog title={t('calibration.title')} subtitle={group.group.name} onClose={onClose}>
      <div className="sc-stack sc-calibration">
        {calibration.isLoading ? null : info ? (
          <CalibrationDetails info={info} group={group} />
        ) : (
          <>
            <p className="sc-help">{t('calibration.intro')}</p>
            <ImportForm groupId={groupId} />
          </>
        )}
        <div className="sc-dialog-footer sc-import-footer">
          <ButtonSm text={t('calibration.close')} buttonType="quaternary" onClick={onClose} />
        </div>
      </div>
    </Dialog>
  );
}

function ImportForm({groupId, replacing}: {groupId: string; replacing?: boolean}) {
  const {t} = useTranslation();
  const [path, setPath] = useState('');
  const [importCalibration, importing] = useImportCalibrationMutation();
  const reason = path.trim() ? null : t('calibration.needFile');
  const submit = () => {
    if (reason) return;
    void importCalibration({groupId, importCalibrationRequest: {path: path.trim()}})
      .unwrap()
      .then(() => setPath(''))
      .catch(() => undefined);
  };
  return (
    <div className="sc-stack">
      <div className="sc-settings">
        <PathField
          label={replacing ? t('calibration.replaceFile') : t('calibration.file')}
          info={t('calibration.info.file')}
          value={path}
          onChange={setPath}
          mode="file"
          remember="recordings"
          extensions={['.toml']}
          placeholder={t('calibration.filePlaceholder')}
        />
      </div>
      <div className="sc-dialog-footer">
        {importing.error && <span className="sc-notice sc-notice-danger sc-footer-note" role="alert">{apiErrorMessage(importing.error)}</span>}
        <SubmitButton text={replacing ? t('calibration.replace') : t('calibration.import')} disabledReason={reason} busy={importing.isLoading} onClick={submit} />
      </div>
    </div>
  );
}

function CalibrationDetails({info, group}: {info: CalibrationInfo; group: GroupSummary}) {
  const {t} = useTranslation();
  const groupId = group.group.group_id!;
  const [setAssignment, setting] = useSetCalibrationAssignmentMutation();
  const [runTest, testing] = useTestCalibrationAssignmentMutation();
  const [remove, removing] = useDeleteCalibrationMutation();
  const [test, setTest] = useState<MatchTestResponse | null>(null);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const videos = new Map(group.videos.map((v) => [v.video_id!, v]));
  const cameras = new Map(info.cameras.map((c) => [c.camera_id, c]));
  const calibrated = info.views.filter((v) => v.state === 'calibrated').length;

  const choose = (videoId: string, cameraId: string, rescale: boolean, matchedBy: 'user' | 'test' = 'user') =>
    setAssignment({groupId, setAssignmentRequest: {assignment: {[videoId]: cameraId === NONE ? null : {camera_id: cameraId, rescale, matched_by: matchedBy}}}});
  const applyCandidate = (c: AssignmentCandidate) =>
    void setAssignment({
      groupId,
      setAssignmentRequest: {
        assignment: Object.fromEntries(
          Object.entries(c.assignment).map(([vid, cid]) => [vid, {camera_id: cid, rescale: c.rescaled.includes(vid), matched_by: 'test' as const}]),
        ),
      },
    })
      .unwrap()
      .then(() => setTest(null))
      .catch(() => undefined);
  const error = apiErrorMessage(setting.error) ?? apiErrorMessage(testing.error) ?? apiErrorMessage(removing.error);

  return (
    <>
      <dl className="sc-calibration-source">
        <dt>{t('calibration.source')}</dt>
        <dd className="sc-mono" title={info.source_path}>{info.source_path.split(/[\\/]/).pop()}</dd>
        <dt>{t('calibration.format')}</dt>
        <dd>{t(`calibration.formats.${info.source_format}`)}</dd>
        {info.reprojection_error_px !== null && (
          <>
            <dt>{t('calibration.reportedError')}</dt>
            <dd className="tabular">{t('calibration.px', {value: info.reprojection_error_px.toFixed(2)})}</dd>
          </>
        )}
        <dt>{t('calibration.views')}</dt>
        <dd className="tabular" data-calibrated={calibrated}>{t('calibration.calibratedCount', {count: calibrated, total: info.views.length})}</dd>
      </dl>
      {!info.active && <p className="sc-notice sc-notice-warning">{t('calibration.inactive')}</p>}
      <table className="sc-mini-table sc-calibration-table">
        <thead>
          <tr>
            <th scope="col">{t('calibration.view')}</th>
            <th scope="col">{t('calibration.camera')}</th>
            <th scope="col">{t('calibration.state')}</th>
          </tr>
        </thead>
        <tbody>
          {info.views.map((view) => {
            const video = videos.get(view.video_id);
            if (!video) return null;
            const camera = view.camera_id ? cameras.get(view.camera_id) : undefined;
            const scale = camera ? uniformScale(camera.image_size, [video.width, video.height]) : null;
            const canRescale = !!camera && scale !== null && scale !== 1;
            return (
              <tr key={view.video_id} data-video={view.video_id} data-state={view.state}>
                <th scope="row" title={video.path}>
                  {viewLabel(video)} <span className="sc-muted tabular">{video.width}×{video.height}</span>
                </th>
                <td>
                  <Select
                    compact
                    aria-label={t('calibration.cameraFor', {view: viewLabel(video)})}
                    value={view.camera_id ?? NONE}
                    disabled={setting.isLoading}
                    onChange={(e) => {
                      const next = cameras.get(e.target.value);
                      const s = next ? uniformScale(next.image_size, [video.width, video.height]) : null;
                      void choose(view.video_id, e.target.value, s !== null && s !== 1 && view.rescale);
                    }}
                  >
                    <option value={NONE}>{t('calibration.noCamera')}</option>
                    {info.cameras.map((c) => (
                      <option key={c.camera_id} value={c.camera_id}>
                        {cameraLabel(c)} ({c.image_size[0]}×{c.image_size[1]})
                      </option>
                    ))}
                  </Select>
                  {canRescale && (
                    <Checkbox
                      className="sc-calibration-rescale"
                      label={t('calibration.rescale', {scale: scale!.toFixed(3)})}
                      checked={view.rescale}
                      disabled={setting.isLoading}
                      onChange={(on) => void choose(view.video_id, view.camera_id!, on)}
                    />
                  )}
                </td>
                <td>
                  <span className={`sc-status-chip sc-calibration-state is-${view.state}`}>{t(`calibration.states.${view.state}`)}</span>
                  {view.matched_by && view.state === 'calibrated' && <span className="sc-muted"> {t(`calibration.matchedBy.${view.matched_by}`)}</span>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {info.unassigned_cameras.length > 0 && (
        <p className="sc-muted">{t('calibration.unassigned', {cameras: info.unassigned_cameras.map((id) => cameraLabel(cameras.get(id)!)).join(', ')})}</p>
      )}

      <div className="sc-row">
        <ButtonSm
          text={testing.isLoading ? t('calibration.testing') : t('calibration.test')}
          buttonType="secondary"
          disabled={testing.isLoading}
          onClick={() => void runTest({groupId}).unwrap().then(setTest).catch(() => setTest(null))}
        />
        <AnchoredInfo title={t('calibration.test')} text={t('calibration.testHelp')} />
      </div>
      {test && <TestResults test={test} videos={videos} cameras={cameras} onUse={applyCandidate} busy={setting.isLoading} />}

      {info.active && calibrated >= 2 && <ReprojectionQA group={group} />}

      <ImportForm groupId={groupId} replacing />
      <div className="sc-row">
        {confirmRemove ? (
          <>
            <span>{t('calibration.removeConfirm')}</span>
            <ButtonSm text={t('calibration.remove')} buttonType="btn-danger" onClick={() => void remove({groupId})} />
            <ButtonSm text={t('calibration.cancel')} buttonType="quaternary" onClick={() => setConfirmRemove(false)} />
          </>
        ) : (
          <Button onClick={() => setConfirmRemove(true)}>
            {t('calibration.remove')}
          </Button>
        )}
      </div>
      {error && <p className="sc-notice sc-notice-danger" role="alert">{error}</p>}
    </>
  );
}

function TestResults({test, videos, cameras, onUse, busy}: {
  test: MatchTestResponse;
  videos: Map<string, Video>;
  cameras: Map<string, CameraModel>;
  onUse: (c: AssignmentCandidate) => void;
  busy: boolean;
}) {
  const {t} = useTranslation();
  return (
    <div className="sc-stack sc-calibration-test">
      {test.ambiguous && <p className="sc-notice sc-notice-warning">{t('calibration.ambiguous')}</p>}
      <ol className="sc-calibration-candidates">
        {test.candidates.map((c, i) => (
          <li key={i} data-rank={i}>
            <span className="tabular">
              {c.median_error_px === null ? t('calibration.failed') : t('calibration.medianError', {value: c.median_error_px.toFixed(2)})}
            </span>
            <span className="sc-muted tabular">
              {t('calibration.points', {count: c.points})}
              {c.failed_points > 0 && ` · ${t('calibration.failedPoints', {count: c.failed_points})}`}
            </span>
            <span className="sc-calibration-mapping">
              {Object.entries(c.assignment)
                .map(([vid, cid]) => `${videos.get(vid) ? viewLabel(videos.get(vid)!) : vid} → ${cameras.get(cid) ? cameraLabel(cameras.get(cid)!) : cid}${c.rescaled.includes(vid) ? ' ⤢' : ''}`)
                .join(', ')}
            </span>
            <ButtonSm text={t('calibration.use')} buttonType="secondary" disabled={busy} onClick={() => onUse(c)} />
          </li>
        ))}
      </ol>
    </div>
  );
}

/** A camera's name, falling back to its section id when the name is a long file stem. */
export function cameraLabel(camera: CameraModel): string {
  return camera.name && camera.name !== camera.camera_id ? `${camera.camera_id} · ${camera.name}` : camera.camera_id;
}
