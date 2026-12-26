/** Import a DeepLabCut project (01 §Importers): its labels, and its trained model.
 *
 * Choose the DeepLabCut project folder (and, optionally, a folder to look for its videos in).
 * A dry run checks every candidate video against each labeled-data folder's images and
 * proposes where each folder goes: a video of this project, a video file found on disk (added
 * to the target group), or an image set of the folder's images when the video is gone.
 * Changing a choice runs the dry run again with the same frame checks. "Import" applies it:
 * one undo step per group, and the trained model copied into the project. */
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
  useDlcImportReportQuery,
  useGetJobQuery,
  useGetSkeletonQuery,
  useImportDlcProjectMutation,
  useListGroupsQuery,
  type DlcFolderReport,
  type DlcImportReport,
  type DlcImportRequest,
  type FolderTarget,
} from '../../api/api';
import {formatBytes} from '../../components/PathPicker';
import {PathField} from '../../components/PathField';
import {SubmitButton} from '../../components/SubmitButton';
import {Select} from '../../components/Select';
import {Button} from '../../components/Button';
import {Field} from '../../components/Field';

const ADD_KEYPOINT = '+new';
const SKIP = '';
const NEW_GROUP = '';
const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);

interface Choices {
  targets: Record<string, FolderTarget>;
  keypointMap: Record<string, string | null>;
  groupId: string;
  unmatched: 'image_set' | 'skip';
  onConflict: 'keep' | 'replace';
  useCorrections: boolean;
  adoptModel: boolean;
}

const NO_CHOICES: Choices = {
  targets: {}, keypointMap: {}, groupId: NEW_GROUP, unmatched: 'image_set', onConflict: 'keep',
  useCorrections: true, adoptModel: true,
};

const targetKey = (t: FolderTarget) => (t.ref ? `${t.kind}:${t.ref}` : t.kind);
function parseKey(key: string): FolderTarget {
  const i = key.indexOf(':');
  return i < 0 ? {kind: key as FolderTarget['kind']} : {kind: key.slice(0, i) as FolderTarget['kind'], ref: key.slice(i + 1)};
}

function useImportJob() {
  const [start, starting] = useImportDlcProjectMutation();
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useGetJobQuery(jobId ? {jobId} : skipToken, {pollingInterval: 400, skipPollingIfUnfocused: false});
  const state = job.data?.job_id === jobId ? job.data?.state : undefined;
  const running = starting.isLoading || (jobId !== null && (!state || !TERMINAL.has(state)));
  const report = useDlcImportReportQuery(jobId && state === 'succeeded' ? {jobId} : skipToken);
  const run = async (request: DlcImportRequest) => {
    setJobId(null);
    const started = await start({dlcImportRequest: request}).unwrap();
    setJobId(started.job.job_id);
  };
  const error = apiErrorMessage(starting.error) ?? (state === 'failed' ? job.data?.error?.message ?? 'failed' : null);
  return {run, running, progress: running ? job.data?.message || null : null, report: report.currentData ?? null, error};
}

export function DlcImportDialog({onClose}: {onClose: () => void}) {
  const {t} = useTranslation();
  const [dlcPath, setDlcPath] = useState('');
  const [searchPath, setSearchPath] = useState('');
  const [choices, setChoices] = useState<Choices>(NO_CHOICES);
  const check = useImportJob();
  const apply = useImportJob();
  const [shown, setShown] = useState<DlcImportReport | null>(null);
  const report = check.report ?? shown;
  if (check.report && check.report !== shown) setShown(check.report);
  const dispatch = useDispatch();
  const navigate = useNavigate();
  const applied = apply.report?.applied ? apply.report : null;
  useEffect(() => {
    if (applied) dispatch(api.util.invalidateTags(['labels', 'groups', 'projects', 'models', 'runs']));
  }, [applied, dispatch]);

  const request = (c: Choices, dryRun: boolean, checks: DlcImportReport['checks'] | null): DlcImportRequest => ({
    dlc_path: dlcPath.trim(),
    search_paths: searchPath.trim() ? [searchPath.trim()] : [],
    group_id: c.groupId || null,
    folder_targets: c.targets,
    keypoint_map: c.keypointMap,
    unmatched: c.unmatched,
    on_conflict: c.onConflict,
    use_corrections: c.useCorrections,
    adopt_model: c.adoptModel,
    checks,
    dry_run: dryRun,
  });
  const recheck = (c: Choices) => {
    setChoices(c);
    void check.run(request(c, true, report?.checks ?? null)).catch(() => undefined);
  };
  const startOver = () => {
    setShown(null);
    setChoices(NO_CHOICES);
    void check.run(request(NO_CHOICES, true, null)).catch(() => undefined);
  };

  if (applied) {
    const groupId = applied.group_id ?? Object.keys(applied.action_ids ?? {})[0];
    return (
      <Dialog title={t('dlcImport.title')} subtitle={applied.task} onClose={onClose}>
        <div className="sc-import" role="status">
          <p className="sc-import-summary">{t('dlcImport.done', {count: applied.observations ?? 0, frames: applied.frames ?? 0})}</p>
          {(applied.keypoints_added ?? []).length > 0 && <p>{t('import.doneKeypoints', {names: applied.keypoints_added!.join(', ')})}</p>}
          {applied.model.model_id && <p>{t('dlcImport.doneModel', {name: applied.model.model_id, count: applied.model.runs?.length ?? 0})}</p>}
          <p className="sc-help">{t('dlcImport.undoHint')}</p>
          <div className="sc-dialog-footer sc-import-footer">
            <Button onClick={onClose}>{t('import.close')}</Button>
            {groupId && <ButtonSm text={t('import.label')} className="primary accent" onClick={() => navigate(`/label/${groupId}`)} />}
          </div>
        </div>
      </Dialog>
    );
  }

  const pathReason = dlcPath.trim() ? null : t('dlcImport.needPath');
  const busy = check.running || apply.running;
  const importReason = !report ? t('import.checkFirst') : check.running ? t('import.checking') : !report.observations ? t('import.nothing') : null;

  return (
    <Dialog title={t('dlcImport.title')} subtitle={report?.task ?? ''} onClose={onClose}>
      <div className="sc-import">
        <p className="sc-help">{t('dlcImport.intro')}</p>
        <div className="sc-settings">
          <PathField label={t('dlcImport.project')} info={t('dlcImport.info.project')} value={dlcPath} onChange={setDlcPath} mode="folder" remember="imports" />
          <PathField label={t('dlcImport.searchIn')} info={t('dlcImport.info.searchIn')} value={searchPath} onChange={setSearchPath} mode="folder"
            remember="recordings" placeholder={t('dlcImport.searchHint')} />
        </div>
        <div className="sc-row">
          <SubmitButton secondary text={report ? t('import.checkAgain') : t('import.check')} disabledReason={pathReason} busy={busy} onClick={startOver} />
          {busy && <span className="sc-muted" role="status">{(check.running ? check.progress : apply.progress) ?? t('import.working')}</span>}
        </div>
        {check.error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: check.error})}</p>}
        {report && <Review report={report} choices={choices} disabled={busy} onChange={recheck} />}
        {apply.error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: apply.error})}</p>}
        <div className="sc-dialog-footer sc-import-footer">
          <Button onClick={onClose}>{t('import.cancel')}</Button>
          <SubmitButton
            text={t('import.apply', {count: report?.observations ?? 0})}
            disabledReason={importReason}
            busy={busy}
            onClick={() => report && void apply.run(request(choices, false, report.checks ?? null)).catch(() => undefined)}
          />
        </div>
      </div>
    </Dialog>
  );
}

function Dialog({title, subtitle, onClose, children}: {title: string; subtitle: string; onClose: () => void; children: React.ReactNode}) {
  return createPortal(
    <PipelineDialog title={title} subtitle={subtitle} onClose={onClose}>
      {children}
    </PipelineDialog>,
    document.body,
  );
}

function Review({report, choices, disabled, onChange}: {
  report: DlcImportReport;
  choices: Choices;
  disabled: boolean;
  onChange: (c: Choices) => void;
}) {
  const {t} = useTranslation();
  const skeleton = useGetSkeletonQuery();
  const groups = useListGroupsQuery({});
  const keypoints = [...(skeleton.data?.keypoints ?? [])].filter((k) => !k.archived).sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
  const targetGroups = (groups.data ?? []).filter((g) => g.group.kind !== 'synchronized');
  const model = report.model;
  const corrections = report.folders.reduce((n, f) => n + (f.candidates.find((c) => targetKey(c.target) === targetKey(f.target))?.corrected ?? 0), 0);

  return (
    <div className="sc-stack sc-import-review" aria-busy={disabled}>
      <p className="sc-import-summary" data-observations={report.observations}>
        {t('dlcImport.summary', {count: report.observations ?? 0, frames: report.frames ?? 0, absent: report.absent ?? 0})}
      </p>

      <h3 className="sc-subtitle">{t('dlcImport.folders')}</h3>
      <table className="sc-mini-table sc-import-table">
        <thead><tr><th>{t('dlcImport.folder')}</th><th>{t('dlcImport.labeledImages')}</th><th>{t('import.into')}</th><th /></tr></thead>
        <tbody>
          {report.folders.map((f) => (
            <FolderRow key={f.name} folder={f} disabled={disabled}
              onChange={(target) => onChange({...choices, targets: {...choices.targets, [f.name]: target}})} />
          ))}
        </tbody>
      </table>
      <div className="sc-settings">
        {(report.new_group || choices.groupId) && (
          <Field label={t('dlcImport.group')} info={t('dlcImport.info.group')}>
            <SettingSelectInput label={t('dlcImport.group')} value={choices.groupId} disabled={disabled}
              options={[
                {value: NEW_GROUP, label: t('dlcImport.newGroup', {name: report.group_name})},
                ...targetGroups.map((g) => ({value: g.group.group_id!, label: g.group.name})),
              ]}
              onChange={(groupId) => onChange({...choices, groupId})} />
          </Field>
        )}
        <Field label={t('dlcImport.rows.unmatched')} info={t('dlcImport.info.unmatched')}>
          <SettingToggleSwitch label={t('dlcImport.rows.unmatched')} isToggled={choices.unmatched === 'image_set'} disabled={disabled}
            onToggle={(on) => onChange({...choices, unmatched: on ? 'image_set' : 'skip'})} />
        </Field>
        {corrections > 0 && (
          <Field label={t('dlcImport.rows.useCorrections')} info={t('dlcImport.useCorrections', {count: corrections})}>
            <SettingToggleSwitch label={t('dlcImport.rows.useCorrections')} isToggled={choices.useCorrections} disabled={disabled}
              onToggle={(on) => onChange({...choices, useCorrections: on})} />
          </Field>
        )}
      </div>

      <h3 className="sc-subtitle">{t('dlcImport.bodyparts')}</h3>
      <table className="sc-mini-table sc-import-table">
        <thead><tr><th>{t('dlcImport.bodypart')}</th><th>{t('import.placed')}</th><th>{t('import.into')}</th></tr></thead>
        <tbody>
          {report.points.map((p) => (
            <tr key={p.name} data-dlc-bodypart={p.name}>
              <td className="sc-ellipsis" title={p.name}>{p.name}</td>
              <td className="tabular">{p.points}</td>
              <td>
                <Select compact aria-label={t('import.pointFor', {name: p.name})} value={p.target ?? SKIP} disabled={disabled}
                  onChange={(e) => onChange({...choices, keypointMap: {...choices.keypointMap, [p.name]: e.target.value || null}})}>
                  <option value={ADD_KEYPOINT}>{t('import.addKeypoint')}</option>
                  <option value={SKIP}>{t('import.dontImport')}</option>
                  {keypoints.map((k) => <option key={k.keypoint_id} value={k.keypoint_id}>{k.name}</option>)}
                </Select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {(report.keypoints_added ?? []).length > 0 && <p className="sc-help">{t('import.newKeypoints', {names: report.keypoints_added!.join(', ')})}</p>}
      {(report.edges_added ?? []).length > 0 && (
        <p className="sc-help">{t('dlcImport.edges', {edges: report.edges_added!.map((e) => e.join('–')).join(', ')})}</p>
      )}
      {(report.unchanged ?? 0) > 0 && <p className="sc-muted">{t('import.unchanged', {count: report.unchanged})}</p>}
      {(report.conflicts ?? 0) > 0 && (
        <div className="sc-settings">
          <p className="settings-note">{t('import.conflicts', {count: report.conflicts})}</p>
          <Field label={t('import.onConflict')} info={t('import.info.onConflict')}>
            <SettingSelectInput label={t('import.onConflict')} value={choices.onConflict} disabled={disabled}
              options={(['keep', 'replace'] as const).map((mode) => ({value: mode, label: t(`import.conflict.${mode}`)}))}
              onChange={(mode) => onChange({...choices, onConflict: mode})} />
          </Field>
        </div>
      )}
      {(report.out_of_image ?? 0) > 0 && <p className="sc-notice sc-notice-warning">{t('import.outOfImage', {count: report.out_of_image})}</p>}

      <h3 className="sc-subtitle">{t('dlcImport.model')}</h3>
      {model.adoptable ? (
        <div className="sc-settings">
          <Field label={t('dlcImport.rows.adopt')}
            info={`${t('dlcImport.adopt', {count: model.runs?.length ?? 0, size: formatBytes(model.size_bytes ?? 0)})} ${model.retrainable ? t('dlcImport.retrainable') : t('dlcImport.notRetrainable')}`}>
            <SettingToggleSwitch label={t('dlcImport.rows.adopt')} isToggled={choices.adoptModel} disabled={disabled}
              onToggle={(on) => onChange({...choices, adoptModel: on})} />
          </Field>
        </div>
      ) : (
        <p className="sc-muted">{model.reason}</p>
      )}

      {(report.warnings ?? []).map((w) => <p key={w} className="sc-notice sc-notice-warning">{w}</p>)}
    </div>
  );
}

function FolderRow({folder, disabled, onChange}: {folder: DlcFolderReport; disabled: boolean; onChange: (t: FolderTarget) => void}) {
  const {t} = useTranslation();
  const chosen = folder.candidates.find((c) => targetKey(c.target) === targetKey(folder.target));
  const outcome = [
    chosen && !chosen.problem ? t('dlcImport.matched', {matched: chosen.matched ?? 0, count: chosen.checked ?? 0}) : null,
    folder.to_video ? t('dlcImport.toVideo', {count: folder.to_video}) : null,
    folder.to_image_set ? t('dlcImport.toImageSet', {count: folder.to_image_set}) : null,
    folder.left_out ? t('dlcImport.leftOut', {count: folder.left_out}) : null,
  ].filter(Boolean).join(' · ');
  return (
    <tr data-dlc-folder={folder.name} data-target={folder.target.kind}>
      <td className="sc-mono sc-ellipsis" title={folder.name}>{folder.name}</td>
      <td className="tabular">{folder.labeled_images}</td>
      <td>
        <Select compact aria-label={t('dlcImport.targetFor', {name: folder.name})} value={targetKey(folder.target)} disabled={disabled}
          onChange={(e) => onChange(parseKey(e.target.value))}>
          {folder.candidates.map((c) => (
            <option key={targetKey(c.target)} value={targetKey(c.target)}>
              {c.problem
                ? t('dlcImport.candidateProblem', {name: c.label, problem: c.problem})
                : t('dlcImport.candidate', {name: c.label, matched: c.matched ?? 0, count: c.checked ?? 0})}
            </option>
          ))}
          <option value="images">{t('dlcImport.imageSet', {count: folder.images})}</option>
          <option value="skip">{t('import.dontImport')}</option>
        </Select>
      </td>
      <td className="sc-muted">{outcome}</td>
    </tr>
  );
}
