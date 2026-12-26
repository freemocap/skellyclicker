/** Video groups of the open project, and the add-recording form (03 §Groups & videos).
 * M0: paths are typed or pasted; folder discovery and native dialogs come later. */
import {ButtonSm} from '@freemocap/ui';
import {useState, type FormEvent} from 'react';
import {useTranslation} from 'react-i18next';
import {useNavigate} from 'react-router-dom';
import {
  apiErrorMessage,
  useAddVideosMutation,
  useCreateGroupMutation,
  useListGroupsQuery,
  type CreateGroupRequest,
  type GroupSummary,
  type Video,
} from '../../api/api';
import {PathPicker} from '../../components/PathPicker';
import {DlcImportDialog} from '../imports/DlcImportDialog';
import {FindMovedDialog, RelinkVideo} from './RelinkDialog';
import {LegacyImportDialog} from '../imports/LegacyImportDialog';
import {CalibrationDialog} from '../calibration/CalibrationDialog';
import {SubmitButton} from '../../components/SubmitButton';
import {suggestGroupName} from './groupName';
import {Select} from '../../components/Select';
import {Button} from '../../components/Button';
import {Field} from '../../components/Field';

type Kind = CreateGroupRequest['kind'];

export function GroupsPanel() {
  const {t} = useTranslation();
  const groups = useListGroupsQuery({});
  const [adding, setAdding] = useState(false);
  const [importingDlc, setImportingDlc] = useState(false);
  const [findingMoved, setFindingMoved] = useState(false);
  const missing = (groups.data ?? []).reduce((n, g) => n + (g.missing_video_ids?.length ?? 0), 0);

  return (
    <section className="sc-page">
      <div className="sc-page-header">
        <h2 className="sc-title">{t('groups.title')}</h2>
        <Button variant="secondary" onClick={() => setImportingDlc(true)}>{t('groups.importDlc')}</Button>
        {!adding && <ButtonSm text={t('groups.add')} buttonType="secondary" onClick={() => setAdding(true)} />}
      </div>
      {importingDlc && <DlcImportDialog onClose={() => setImportingDlc(false)} />}
      {missing > 0 && (
        <div className="sc-notice sc-notice-warning sc-row" role="status" data-missing={missing}>
          <span>{t('groups.missing', {count: missing})}</span>
          <span className="sc-spacer" />
          <Button variant="secondary" onClick={() => setFindingMoved(true)}>{t('groups.findMoved')}</Button>
        </div>
      )}
      {findingMoved && <FindMovedDialog onClose={() => setFindingMoved(false)} />}
      {adding && (
        <AddRecordingForm
          onDone={() => setAdding(false)}
          takenNames={new Set((groups.data ?? []).map((g) => g.group.name))}
        />
      )}
      {groups.data?.length === 0 && !adding && <p className="sc-muted">{t('groups.empty')}</p>}
      <ul className="sc-group-list">
        {groups.data?.map((g) => <GroupRow key={g.group.group_id} summary={g} />)}
      </ul>
    </section>
  );
}

function GroupRow({summary}: {summary: GroupSummary}) {
  const {t} = useTranslation();
  const navigate = useNavigate();
  const {group, videos, problems} = summary;
  const [importing, setImporting] = useState(false);
  const [calibrating, setCalibrating] = useState(false);
  const frames = summary.shared_frame_range ? summary.shared_frame_range[1] - summary.shared_frame_range[0] : null;
  return (
    <li className="sc-card sc-group">
      <div className="sc-group-head">
        <strong className="text-white">{group.name}</strong>
        <span className="sc-muted">{t(`groups.kinds.${group.kind}`)}</span>
        <span className="sc-muted">{t('groups.videos', {count: videos.length})}</span>
        {frames !== null && <span className="sc-muted tabular">{t('groups.frames', {count: frames})}</span>}
        <span className="sc-muted tabular">{t('groups.labeled', {count: summary.labeled_frames})}</span>
        {group.calibration_id && <span className="sc-muted" data-calibrated>{t('groups.calibrated')}</span>}
        <span className="sc-spacer" />
        {group.kind === 'synchronized' && (
          <Button variant="secondary" onClick={() => setCalibrating(true)} disabled={videos.length === 0}>
            {t('groups.calibration')}
          </Button>
        )}
        <Button variant="secondary" onClick={() => setImporting(true)} disabled={videos.length === 0}>
          {t('groups.importLabels')}
        </Button>
        <ButtonSm text={t('groups.open')} buttonType="secondary" onClick={() => navigate(`/label/${group.group_id}`)} disabled={videos.length === 0} />
      </div>
      <ul className="sc-video-list">
        {videos.map((v) => <VideoRow key={v.video_id} video={v} missing={summary.missing_video_ids.includes(v.video_id!)} />)}
      </ul>
      {problems.map((p) => (
        <p key={p} className="sc-notice sc-notice-warning">{p}</p>
      ))}
      {importing && <LegacyImportDialog group={summary} onClose={() => setImporting(false)} />}
      {calibrating && <CalibrationDialog group={summary} onClose={() => setCalibrating(false)} />}
    </li>
  );
}

function VideoRow({video, missing}: {video: Video; missing: boolean}) {
  const {t} = useTranslation();
  const status = video.index_status ?? 'pending';
  return (
    <li className="sc-video">
      <span className="sc-mono" title={video.path}>{video.camera_id ?? video.path.split(/[\\/]/).pop()}</span>
      <span className="sc-muted tabular">{video.width}×{video.height}</span>
      {video.media === 'images' ? (
        <span className="sc-muted tabular" data-media="images">{t('groups.imageSet')} · {t('groups.images', {count: video.frame_count})}</span>
      ) : (
        <span className="sc-muted tabular">{t('groups.frames', {count: video.frame_count})}</span>
      )}
      {missing ? (
        <RelinkVideo video={video} />
      ) : (
        <span className={`sc-status sc-status-${status}`}>{t(`groups.status.${status}`)}</span>
      )}
      {video.index_warnings?.map((w) => <span key={w} className="sc-notice-warning">{w}</span>)}
    </li>
  );
}

function AddRecordingForm({onDone, takenNames}: {onDone: () => void; takenNames: ReadonlySet<string>}) {
  const {t} = useTranslation();
  const [createGroup, creating] = useCreateGroupMutation();
  const [addVideos, adding] = useAddVideosMutation();
  // The name follows the suggestion until the user edits it.
  const [typedName, setTypedName] = useState<string | null>(null);
  const [kind, setKind] = useState<Kind>('synchronized');
  const [paths, setPaths] = useState('');
  const [picking, setPicking] = useState(false);
  const [pickingImages, setPickingImages] = useState(false);
  const busy = creating.isLoading || adding.isLoading;

  const list = paths.split('\n').map((p) => p.trim()).filter(Boolean);
  const suggested = suggestGroupName(list, takenNames);
  const name = typedName ?? suggested;
  const effectiveKind: Kind = list.length === 1 ? 'single' : kind;
  const reason = list.length === 0 ? t('groups.needVideos') : !name.trim() ? t('groups.needName') : null;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (reason || busy) return;
    const group = await createGroup({createGroupRequest: {name: name.trim(), kind: effectiveKind}}).unwrap();
    // Indexing runs as a job; the group list updates from video.indexed events.
    await addVideos({groupId: group.group.group_id!, addVideosRequest: {paths: list}}).unwrap();
    onDone();
  };
  const addPicked = (picked: string[]) => {
    const merged = [...list, ...picked.filter((p) => !list.includes(p))];
    setPaths(merged.join('\n'));
  };
  const error = apiErrorMessage(creating.error) ?? apiErrorMessage(adding.error);

  return (
    <form className="sc-card" onSubmit={(e) => void submit(e).catch(() => undefined)}>
      <h3 className="sc-title">{t('groups.addTitle')}</h3>
      <div className="sc-settings">
        <Field label={t('groups.paths')} info={t('groups.info.paths')}>
          <div className="sc-stack sc-grow">
            <div className="sc-row">
              <Button variant="secondary" onClick={() => setPicking(true)}>
                {t('groups.chooseVideos')}
              </Button>
              <Button variant="secondary" onClick={() => setPickingImages(true)}>
                {t('groups.chooseImages')}
              </Button>
              {list.length > 0 && <span className="sc-muted">{t('groups.videos', {count: list.length})}</span>}
            </div>
            <textarea
              className="setting-text-input"
              aria-label={t('groups.paths')}
              rows={Math.min(8, Math.max(3, list.length + 1))}
              value={paths}
              onChange={(e) => setPaths(e.target.value)}
              placeholder={t('groups.pathsHint')}
            />
          </div>
        </Field>
        <Field label={t('groups.name')} info={t('groups.info.name')}>
          <input className="setting-text-input" value={name} onChange={(e) => setTypedName(e.target.value)} placeholder={suggested} />
        </Field>
        {/* Our Select, not SettingSelectInput: "single" is listed but can't be chosen for several videos. */}
        <Field label={t('groups.kind')} info={t('groups.info.kind')}>
          <Select value={effectiveKind} disabled={list.length === 1} onChange={(e) => setKind(e.target.value as Kind)}
            title={list.length === 1 ? t('groups.singleOnly') : undefined}>
            {(['synchronized', 'unsynchronized', 'single'] as const).map((k) => (
              <option key={k} value={k} disabled={k === 'single' && list.length > 1}>{t(`groups.kinds.${k}`)}</option>
            ))}
          </Select>
        </Field>
      </div>
      <div className="sc-dialog-footer">
        <Button onClick={onDone}>{t('groups.cancel')}</Button>
        <SubmitButton text={busy ? t('groups.adding') : t('groups.submit')} disabledReason={reason} busy={busy} />
      </div>
      {error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: error})}</p>}
      {picking && (
        <PathPicker
          title={t('groups.chooseVideosTitle')}
          mode="videos"
          remember="recordings"
          onChoose={addPicked}
          onClose={() => setPicking(false)}
        />
      )}
      {pickingImages && (
        <PathPicker
          title={t('groups.chooseImagesTitle')}
          mode="folder"
          remember="recordings"
          onChoose={addPicked}
          onClose={() => setPickingImages(false)}
        />
      )}
    </form>
  );
}
