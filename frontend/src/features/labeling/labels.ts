/** Labels for the moment on screen, and the edits to them (04 §Interaction model, Autosave).
 *
 * Every edit is shown at once and sent straight to the backend; there is no save button.
 * Unconfirmed edits live in a pending list drawn over the server's data, so a refetch that
 * raced an edit can't make a fresh point blink away. When the write succeeds the edit is
 * folded into the cached moment; when it fails it is dropped (rolled back) with its error. */
import {useCallback, useMemo, useRef, useState} from 'react';
import {
  api,
  apiErrorMessage,
  useClearObservationsMutation,
  useGetMomentQuery,
  usePutFrameStatusMutation,
  usePutObservationsMutation,
  useRedoMutation,
  useUndoMutation,
  type LabeledFrame,
  type Observation,
  type ObservationIn,
} from '../../api/api';
import {useAppDispatch} from '../../app/store';
import {applyEdit, type Edit} from './edits';

export type {Edit};

export interface ViewLabels {
  /** The video's own frame index for this moment. */
  frameIndex: number;
  observations: Observation[];
  /** The frame's status row, if it has one (01 §LabeledFrame). */
  status: LabeledFrame | null;
}

export interface UndoConfirmation {
  author: string | null;
  startedAt: string | null;
  proceed: () => void;
}

function toObservation(o: ObservationIn): Observation {
  return {
    video_id: o.video_id,
    frame_index: o.frame_index,
    keypoint_id: o.keypoint_id,
    x: o.x ?? null,
    y: o.y ?? null,
    visibility: o.visibility ?? 'visible',
    origin: o.origin ?? 'human',
  };
}

/** The labels of shared frame `frame` (server data + pending edits) and the edit operations.
 * Only data for exactly this moment is returned, never the previous frame's while loading. */
export function useMomentLabels(groupId: string, frame: number | null) {
  const dispatch = useAppDispatch();
  const moment = useGetMomentQuery({groupId, frame: frame ?? 0}, {skip: frame === null});
  const [putObservations] = usePutObservationsMutation();
  const [clearObservations] = useClearObservationsMutation();
  const [undoMutation] = useUndoMutation();
  const [putFrameStatus] = usePutFrameStatusMutation();
  const [redoMutation] = useRedoMutation();
  const [pending, setPending] = useState<{id: number; edit: Edit}[]>([]);
  const [requests, setRequests] = useState(0);
  const nextId = useRef(0);
  const [error, setError] = useState<string | null>(null);
  const [confirmUndo, setConfirmUndo] = useState<UndoConfirmation | null>(null);

  const current = moment.currentData;
  const ready = !!current && current.shared_frame === frame;
  const views = useMemo(() => {
    const out: Record<string, ViewLabels> = {};
    if (!ready) return out;
    const copy = current.views.map((v) => ({...v, observations: [...v.observations]}));
    for (const {edit} of pending) applyEdit(copy, edit);
    for (const v of copy) out[v.video_id] = {frameIndex: v.frame_index, observations: v.observations, status: v.frame};
    return out;
  }, [current, ready, pending]);

  const track = useCallback(async (request: () => Promise<unknown>) => {
    setRequests((n) => n + 1);
    try {
      await request();
      setError(null);
      return true;
    } catch (e) {
      setError(apiErrorMessage(e) ?? String(e));
      return false;
    } finally {
      setRequests((n) => n - 1);
    }
  }, []);

  const submit = useCallback(
    async (edit: Edit, request: () => Promise<unknown>) => {
      const id = nextId.current++;
      const atFrame = frame;
      setPending((p) => [...p, {id, edit}]);
      const ok = await track(request);
      if (ok && atFrame !== null) {
        dispatch(api.util.updateQueryData('getMoment', {groupId, frame: atFrame}, (draft) => applyEdit(draft.views, edit)));
      }
      setPending((p) => p.filter((e) => e.id !== id));
    },
    [track, dispatch, groupId, frame],
  );

  const put = useCallback(
    (o: ObservationIn) =>
      submit({kind: 'put', observation: toObservation(o)}, () => putObservations({putObservationsRequest: {observations: [o]}}).unwrap()),
    [submit, putObservations],
  );

  const clear = useCallback(
    (videoId: string, frameIndex: number, keypointId: string) =>
      submit({kind: 'clear', videoId, frameIndex, keypointId}, () =>
        clearObservations({clearObservationsRequest: {keys: [{video_id: videoId, frame_index: frameIndex, keypoint_id: keypointId}]}}).unwrap(),
      ),
    [submit, clearObservations],
  );

  /** Undo is per group; reaching back into an earlier session asks once (01 §Storage). */
  const undo = useCallback(
    () =>
      track(async () => {
        try {
          await undoMutation({groupId}).unwrap();
        } catch (e) {
          const body = (e as {data?: {error?: {code?: string; details?: {author?: string | null; started_at?: string | null}}}}).data?.error;
          if (body?.code !== 'confirm_required') throw e;
          setConfirmUndo({
            author: body.details?.author ?? null,
            startedAt: body.details?.started_at ?? null,
            proceed: () => {
              setConfirmUndo(null);
              void track(() => undoMutation({groupId, confirm: true}).unwrap());
            },
          });
        }
      }),
    [track, undoMutation, groupId],
  );

  const setStatus = useCallback(
    (videoId: string, frameIndex: number, status: LabeledFrame['status']) =>
      track(() => putFrameStatus({videoId, frameIndex, frameStatusRequest: {status}}).unwrap()),
    [track, putFrameStatus],
  );

  const redo = useCallback(() => track(() => redoMutation({groupId}).unwrap()), [track, redoMutation, groupId]);

  return {
    views,
    ready,
    put,
    clear,
    undo,
    redo,
    setStatus,
    saving: requests > 0,
    error,
    dismissError: useCallback(() => setError(null), []),
    confirmUndo,
    cancelUndo: useCallback(() => setConfirmUndo(null), []),
  };
}
