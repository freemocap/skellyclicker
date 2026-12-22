/** The app's API: generated endpoints (`npm run api`) plus hand-written cache behaviour. */
import {api as generated, addTagTypes} from './generated';

export * from './generated';

export const api = generated.enhanceEndpoints({
  addTagTypes: ['predictionSummary'],
  endpoints: {
    // Opening or closing a project changes every resource: drop all cached data.
    openProject: {invalidatesTags: [...addTagTypes]},
    createProject: {invalidatesTags: [...addTagTypes]},
    closeProject: {
      invalidatesTags: [],
      async onQueryStarted(_arg, {dispatch, queryFulfilled}) {
        if (await queryFulfilled.then(() => true, () => false)) forgetProject(dispatch);
      },
    },
    createGroup: {invalidatesTags: ['groups']},
    // Predictions don't change the session list; accepting them changes labels.
    queryPredictions: {invalidatesTags: []},
    acceptPredictions: {invalidatesTags: ['labels', 'groups']},
    // Refetched when background prediction saves (predictions.saved), not on session events.
    predictionSummary: {providesTags: ['predictionSummary']},
    startBackgroundPrediction: {invalidatesTags: ['inference', 'jobs']},
    // A dry run (the live preview) changes nothing.
    createDataset: {invalidatesTags: (_r, _e, arg) => (arg.createSnapshotRequest.dry_run ? [] : ['datasets'])},
    addVideos: {invalidatesTags: ['groups', 'jobs', 'calibration']},
    // Importing or removing a calibration changes the group's calibration_id; the assignment
    // test changes nothing.
    importCalibration: {invalidatesTags: ['calibration', 'groups']},
    deleteCalibration: {invalidatesTags: ['calibration', 'groups']},
    testCalibrationAssignment: {invalidatesTags: []},
    // Accepted projections are labels.
    acceptProjections: {invalidatesTags: ['labels', 'groups']},
    // Reprojection QA depends on labels, the calibration and the project's threshold; the
    // frame list's errors (tagged labels) also depend on the threshold.
    getReprojectionQa: {providesTags: ['calibration', 'labels', 'projects']},
    patchProject: {invalidatesTags: ['projects', 'labels']},
    // Remembered position is written often (frame changes): write the returned state into
    // the cache instead of refetching everything tagged "settings".
    patchUserState: {
      invalidatesTags: [],
      async onQueryStarted(_arg, {dispatch, queryFulfilled}) {
        const {data} = await queryFulfilled.catch(() => ({data: null}));
        if (data) dispatch(generated.util.upsertQueryData('getUserState', undefined, data));
      },
    },
  },
});

/** After the project closed (here or by another client): first record "no project" in the
 * health cache, so views that need a project unmount and their queries stop, then drop the
 * rest. Invalidating straight away would refetch every mounted query against a closed
 * project (a 409 no_project each). */
export function forgetProject(dispatch: (action: unknown) => unknown): void {
  dispatch(generated.util.updateQueryData('health', undefined, (h) => {
    h.project = null;
  }));
  setTimeout(() => dispatch(generated.util.invalidateTags([...addTagTypes])), 0);
}

/** The backend's `{"error": {code, message, details}}` body (03 §Errors), if that's what this is. */
export function apiErrorMessage(error: unknown): string | null {
  if (!error || typeof error !== 'object') return null;
  const data = (error as {data?: unknown}).data;
  if (data && typeof data === 'object' && 'error' in data) {
    const e = (data as {error: {message?: string; code?: string}}).error;
    return e.message ?? e.code ?? null;
  }
  if (data && typeof data === 'object' && 'detail' in data) {
    return JSON.stringify((data as {detail: unknown}).detail);
  }
  const status = (error as {status?: unknown}).status;
  return status !== undefined ? String(status) : null;
}
