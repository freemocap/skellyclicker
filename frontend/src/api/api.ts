/** The app's API: generated endpoints (`npm run api`) plus hand-written cache behaviour. */
import {api as generated, addTagTypes} from './generated';

export * from './generated';

export const api = generated.enhanceEndpoints({
  endpoints: {
    // Opening or closing a project changes every resource: drop all cached data.
    openProject: {invalidatesTags: [...addTagTypes]},
    createProject: {invalidatesTags: [...addTagTypes]},
    closeProject: {invalidatesTags: [...addTagTypes]},
    createGroup: {invalidatesTags: ['groups']},
    addVideos: {invalidatesTags: ['groups', 'jobs']},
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
