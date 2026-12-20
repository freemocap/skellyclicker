/** Remembered labeling position (01 §User settings and remembered state): the last group and
 * frame per project, in user state, so reopening Label (or the app) returns to it. */
import {useEffect, useRef} from 'react';
import {useGetProjectQuery, usePatchUserStateMutation} from '../../api/api';

const SAVE_DELAY_MS = 600;

/** Save `groupId`/`frame` shortly after they stop changing (and when leaving the view). */
export function useRememberPosition(groupId: string, frame: number | null): void {
  const project = useGetProjectQuery();
  const [patch] = usePatchUserStateMutation();
  const projectId = project.data?.project_id;
  const pending = useRef<(() => void) | null>(null);

  useEffect(() => {
    if (!projectId || frame === null) return;
    const save = () => {
      pending.current = null;
      void patch({body: {projects: {[projectId]: {last_group_id: groupId, last_frame_index: frame}}}});
    };
    pending.current = save;
    const timer = window.setTimeout(save, SAVE_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [projectId, groupId, frame, patch]);

  // Flush on unmount, so switching tabs right after a frame change still saves it.
  useEffect(() => () => pending.current?.(), []);
}
