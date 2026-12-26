/** Import labels from the original SkellyClicker into one group (01 §Importers, 11 §Migration).
 *
 * Choose the CSV (and optionally `tracked_points.json`), then a dry run reports what would
 * happen: video and point matches (changeable), new keypoints, conflicts with labels already
 * in the group, and the frame-number check against OpenCV. Changing a choice runs the dry run
 * again, reusing the frame check unless the video matches changed. "Import" applies it as one
 * undo step. */
import {skipToken} from '@reduxjs/toolkit/query';
import {ButtonSm, PipelineDialog, SettingSelectInput, SettingToggleSwitch} from '@freemocap/ui';
import {useEffect, useState} from 'react';
import {createPortal} from 'react-dom';
import {useTranslation} from 'react-i18next';
import {useDispatch} from 'react-redux';
import {useNavigate} from 'react-router-dom';
import {
  api,
  apiErrorMessage,
  useGetJobQuery,
  useGetSkeletonQuery,
  useImportLegacyCsvMutation,
  useImportReportQuery,
  type FrameCheck,
  type GroupSummary,
  type LegacyImportReport,
  type LegacyImportRequest,
} from '../../api/api';
import {PathField} from '../../components/PathField';
import {SubmitButton} from '../../components/SubmitButton';
import {viewLabel} from '../labeling/views/FrameView';
import {Select} from '../../components/Select';
import {Button} from '../../components/Button';
import {Field} from '../../components/Field';

const ADD_KEYPOINT = '+new';
const SKIP = '';
const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);

interface Choices {
  videoMap: Record<string, string | null>;
  keypointMap: Record<string, string | null>;
  onConflict: 'keep' | 'replace';
  useCorrections: boolean;
}

const NO_CHOICES: Choices = {videoMap: {}, keypointMap: {}, onConflict: 'keep', useCorrections: true};

/** One import job at a time: its state, and its report once it succeeded. */
function useImportJob() {
  const [start, starting] = useImportLegacyCsvMutation();
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useGetJobQuery(jobId ? {jobId} : skipToken, {pollingInterval: 400, skipPollingIfUnfocused: false});
  const state = job.data?.job_id === jobId ? job.data?.state : undefined;
  const running = starting.isLoading || (jobId !== null && (!state || !TERMINAL.has(state)));
  const report = useImportReportQuery(jobId && state === 'succeeded' ? {jobId} : skipToken);
  const run = async (request: LegacyImportRequest) => {
    setJobId(null);
    const started = await start({legacyImportRequest: request}).unwrap();
    setJobId(started.job.job_id);
  };
  const error = apiErrorMessage(starting.error) ?? (state === 'failed' ? job.data?.error?.message ?? 'failed' : null);
  return {
    run,
    running,
    progress: running ? job.data?.message || null : null,
    report: report.currentData ?? null,
    error,
  };
}

export function LegacyImportDialog({group, onClose}: {group: GroupSummary; onClose: () => void}) {
  const {t} = useTranslation();
  const [csvPath, setCsvPath] = useState('');
  const [trackedPath, setTrackedPath] = useState('');
  const [choices, setChoices] = useState<Choices>(NO_CHOICES);
  const check = useImportJob();
  const apply = useImportJob();
  // The last finished dry run stays on screen while the next one runs.
  const [shown, setShown] = useState<LegacyImportReport | null>(null);
  const report = check.report ?? shown;
  if (check.report && check.report !== shown) setShown(check.report);
  const dispatch = useDispatch();
  const navigate = useNavigate();
  const applied = apply.report?.applied ? apply.report : null;
  useEffect(() => {
    // The project page doesn't follow this group's label events: refresh what changed.
    if (applied) dispatch(api.util.invalidateTags(['labels', 'groups', 'projects']));
  }, [applied, dispatch]);

  const request = (c: Choices, dryRun: boolean, frameCheck: FrameCheck | null): LegacyImportRequest => ({
    csv_path: csvPath.trim(),
    tracked_points_path: trackedPath.trim() || null,
    group_id: group.group.group_id!,
    video_map: c.videoMap,
    keypoint_map: c.keypointMap,
    on_conflict: c.onConflict,
    use_corrections: c.useCorrections,
    frame_check: frameCheck,
    dry_run: dryRun,
  });
  /** Dry run with new choices; the frame check is reused unless videos were re-matched. */
  const recheck = (c: Choices, reuseFrameCheck: boolean) => {
    setChoices(c);
    void check.run(request(c, true, reuseFrameCheck ? report?.frame_check ?? null : null)).catch(() => undefined);
  };
  const startOver = () => {
    setShown(null);
    recheck(NO_CHOICES, false);
  };

  if (apply.report?.applied) {
    return (
      <Dialog title={t('import.title')} subtitle={group.group.name} onClose={onClose}>
        <ImportDone report={apply.report} onLabel={() => navigate(`/label/${group.group.group_id}`)} onClose={onClose} />
      </Dialog>
    );
  }

  const csvReason = csvPath.trim() ? null : t('import.needCsv');
  const importReason = !report
    ? t('import.checkFirst')
    : check.running
      ? t('import.checking')
      : !report.observations
        ? t('import.nothing')
        : null;
  const busy = check.running || apply.running;

  return (
    <Dialog title={t('import.title')} subtitle={group.group.name} onClose={onClose}>
      <div className="sc-import">
        <p className="sc-help">{t('import.intro')}</p>
        <div className="sc-settings">
          <PathField label={t('import.csv')} info={t('import.info.csv')} value={csvPath} onChange={setCsvPath} mode="file" remember="imports" extensions={['.csv']} />
          <PathField label={t('import.trackedPoints')} info={t('import.info.trackedPoints')} value={trackedPath} onChange={setTrackedPath} mode="file"
            remember="imports" extensions={['.json']} placeholder={t('import.optional')} />
        </div>
        <div className="sc-row">
          <SubmitButton secondary text={report ? t('import.checkAgain') : t('import.check')} disabledReason={csvReason} busy={busy} onClick={startOver} />
          {busy && <span className="sc-muted" role="status">{(check.running ? check.progress : apply.progress) ?? t('import.working')}</span>}
        </div>
        {check.error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: check.error})}</p>}
        {report && (
          <ImportReview
            report={report}
            group={group}
            choices={choices}
            disabled={busy}
            onChange={recheck}
          />
        )}
        {apply.error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: apply.error})}</p>}
        <div className="sc-dialog-footer sc-import-footer">
          <Button onClick={onClose}>{t('import.cancel')}</Button>
          <SubmitButton
            text={t('import.apply', {count: report?.observations ?? 0})}
            disabledReason={importReason}
            busy={busy}
            onClick={() => report && void apply.run(request(choices, false, report.frame_check)).catch(() => undefined)}
          />
        </div>
      </div>
    </Dialog>
  );
}

function Dialog({title, subtitle, onClose, children}: {title: string; subtitle: string; onClose: () => void; children: React.ReactNode}) {
  // Portal: opened from inside the group list; the picker inside it portals too.
  return createPortal(
    <PipelineDialog title={title} subtitle={subtitle} onClose={onClose}>
      {children}
    </PipelineDialog>,
    document.body,
  );
}

function ImportReview({report, group, choices, disabled, onChange}: {
  report: LegacyImportReport;
  group: GroupSummary;
  choices: Choices;
  disabled: boolean;
  onChange: (c: Choices, reuseFrameCheck: boolean) => void;
}) {
  const {t} = useTranslation();
  const skeleton = useGetSkeletonQuery();
  const keypoints = [...(skeleton.data?.keypoints ?? [])].filter((k) => !k.archived).sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
  const fc = report.frame_check;
  const corrections = fc.corrections ?? [];
  const unresolved = fc.unresolved ?? [];
  const videoName = (id: string) => {
    const v = group.videos.find((x) => x.video_id === id);
    return v ? viewLabel(v) : id;
  };

  return (
    <div className="sc-stack sc-import-review" aria-busy={disabled}>
      <p className="sc-import-summary" data-observations={report.observations}>
        {t('import.summary', {count: report.observations ?? 0, frames: report.frames ?? 0, complete: report.complete_frames ?? 0})}
      </p>

      <h3 className="sc-subtitle">{t('import.videos')}</h3>
      <table className="sc-mini-table sc-import-table">
        <thead><tr><th>{t('import.originalVideo')}</th><th>{t('import.labeledFrames')}</th><th>{t('import.into')}</th></tr></thead>
        <tbody>
          {report.videos.map((v) => (
            <tr key={v.name} data-legacy-video={v.name}>
              <td className="sc-mono sc-ellipsis" title={v.name}>{v.name}</td>
              <td className="tabular">{v.labeled_frames}</td>
              <td>
                <Select
                  compact
                  aria-label={t('import.videoFor', {name: v.name})}
                  value={v.video_id ?? SKIP}
                  disabled={disabled}
                  onChange={(e) => onChange({...choices, videoMap: {...choices.videoMap, [v.name]: e.target.value || null}}, false)}
                >
                  <option value={SKIP}>{t('import.dontImport')}</option>
                  {group.videos.map((gv) => (
                    <option key={gv.video_id} value={gv.video_id!}>{viewLabel(gv)}</option>
                  ))}
                </Select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <h3 className="sc-subtitle">{t('import.points')}</h3>
      <table className="sc-mini-table sc-import-table">
        <thead><tr><th>{t('import.originalPoint')}</th><th>{t('import.placed')}</th><th>{t('import.into')}</th></tr></thead>
        <tbody>
          {report.points.map((p) => (
            <tr key={p.name} data-legacy-point={p.name}>
              <td className="sc-ellipsis" title={p.name}>{p.name}</td>
              <td className="tabular">{p.points}</td>
              <td>
                <Select
                  compact
                  aria-label={t('import.pointFor', {name: p.name})}
                  value={p.target ?? SKIP}
                  disabled={disabled}
                  onChange={(e) => onChange({...choices, keypointMap: {...choices.keypointMap, [p.name]: e.target.value || null}}, true)}
                >
                  <option value={ADD_KEYPOINT}>{t('import.addKeypoint')}</option>
                  <option value={SKIP}>{t('import.dontImport')}</option>
                  {keypoints.map((k) => (
                    <option key={k.keypoint_id} value={k.keypoint_id}>{k.name}</option>
                  ))}
                </Select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {(report.keypoints_added ?? []).length > 0 && (
        <p className="sc-help">{t('import.newKeypoints', {names: report.keypoints_added!.join(', ')})}</p>
      )}

      {(report.unchanged ?? 0) > 0 && <p className="sc-muted">{t('import.unchanged', {count: report.unchanged})}</p>}
      {(report.conflicts ?? 0) > 0 && (
        <div className="sc-settings">
          <p className="settings-note">{t('import.conflicts', {count: report.conflicts})}</p>
          <Field label={t('import.onConflict')} info={t('import.info.onConflict')}>
            <SettingSelectInput label={t('import.onConflict')} value={choices.onConflict} disabled={disabled}
              options={(['keep', 'replace'] as const).map((mode) => ({value: mode, label: t(`import.conflict.${mode}`)}))}
              onChange={(mode) => onChange({...choices, onConflict: mode}, true)} />
          </Field>
        </div>
      )}
      {(report.out_of_range ?? 0) > 0 && <p className="sc-notice sc-notice-warning">{t('import.outOfRange', {count: report.out_of_range})}</p>}
      {(report.out_of_image ?? 0) > 0 && <p className="sc-notice sc-notice-warning">{t('import.outOfImage', {count: report.out_of_image})}</p>}

      <h3 className="sc-subtitle">{t('import.frameCheck')}</h3>
      <div className="sc-import-check" data-status={fc.status}>
        {fc.status === 'checked' ? (
          <p>{t('import.checked', {matched: fc.matched_frames ?? 0, count: fc.checked_frames ?? 0})}</p>
        ) : (
          <p className="sc-notice sc-notice-warning">{fc.message}</p>
        )}
        {(fc.rotated ?? []).map((r) => (
          <p key={r.video_id} className="sc-help">{t('import.rotated', {name: r.legacy_video, degrees: r.quarter_turns * 90})}</p>
        ))}
        {corrections.length > 0 && (
          <>
            <p>{t('import.corrections', {count: corrections.length})}</p>
            <ul className="sc-import-corrections">
              {corrections.map((c) => (
                <li key={`${c.video_id}:${c.frame_index}`} className="tabular" data-frame={c.frame_index} data-corrected={c.corrected_index}>
                  {t('import.correction', {video: videoName(c.video_id), from: c.frame_index, to: c.corrected_index})}
                </li>
              ))}
            </ul>
            <Field label={t('import.useCorrections')} info={t('import.info.useCorrections')}>
              <SettingToggleSwitch label={t('import.useCorrections')} isToggled={choices.useCorrections} disabled={disabled}
                onToggle={(on) => onChange({...choices, useCorrections: on}, true)} />
            </Field>
          </>
        )}
        {unresolved.length > 0 && (
          <details>
            <summary>{t('import.unresolved', {count: unresolved.length})}</summary>
            <ul>
              {unresolved.slice(0, 200).map((u) => (
                <li key={`${u.video_id}:${u.frame_index}`} className="tabular">
                  {t('import.unresolvedRow', {video: videoName(u.video_id), frame: u.frame_index, reason: u.reason})}
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>

      {(report.warnings ?? []).map((w) => (
        <p key={w} className="sc-notice sc-notice-warning">{w}</p>
      ))}
    </div>
  );
}

function ImportDone({report, onLabel, onClose}: {report: LegacyImportReport; onLabel: () => void; onClose: () => void}) {
  const {t} = useTranslation();
  return (
    <div className="sc-import" role="status">
      <p className="sc-import-summary">{t('import.done', {count: report.observations ?? 0, frames: report.frames ?? 0})}</p>
      {(report.keypoints_added ?? []).length > 0 && (
        <p>{t('import.doneKeypoints', {names: report.keypoints_added!.join(', ')})}</p>
      )}
      <p className="sc-help">{t('import.undoHint')}</p>
      <div className="sc-dialog-footer sc-import-footer">
        <Button onClick={onClose}>{t('import.close')}</Button>
        <ButtonSm text={t('import.label')} className="primary accent" onClick={onLabel} />
      </div>
    </div>
  );
}
