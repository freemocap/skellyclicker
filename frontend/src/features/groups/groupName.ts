/** Default names for new video groups. */

/** Folder names that hold a recording's videos rather than name the recording
 * (FreeMoCap writes `<recording>/synchronized_videos/*.mp4`). */
const GENERIC_FOLDERS = new Set(['synchronized_videos', 'annotated_videos', 'raw_videos', 'videos', 'video']);

function parts(path: string): string[] {
  return path.split(/[\\/]+/).filter(Boolean);
}

/** The recording name implied by the videos' paths: their deepest shared folder, skipping
 * generic video folders. Null if there is none (e.g. no paths, or only a root in common). */
export function recordingName(paths: readonly string[]): string | null {
  if (paths.length === 0) return null;
  let common = parts(paths[0]!).slice(0, -1);
  for (const p of paths.slice(1)) {
    const folders = parts(p).slice(0, -1);
    let i = 0;
    while (i < common.length && i < folders.length && common[i] === folders[i]) i++;
    common = common.slice(0, i);
  }
  while (common.length > 0 && GENERIC_FOLDERS.has(common[common.length - 1]!.toLowerCase())) {
    common = common.slice(0, -1);
  }
  const name = common[common.length - 1];
  return name && !/^[A-Za-z]:$/.test(name) ? name : null;
}

/** `base`, or `base (2)`, `base (3)`… so it doesn't repeat an existing group name. */
export function uniqueName(base: string, taken: ReadonlySet<string>): string {
  if (!taken.has(base)) return base;
  let n = 2;
  while (taken.has(`${base} (${n})`)) n++;
  return `${base} (${n})`;
}

/** Suggested name for a new group: the recording folder's name, else "Group N" (the
 * backend's default too). */
export function suggestGroupName(paths: readonly string[], taken: ReadonlySet<string>): string {
  const fromPaths = recordingName(paths);
  if (fromPaths) return uniqueName(fromPaths, taken);
  let n = 1;
  while (taken.has(`Group ${n}`)) n++;
  return `Group ${n}`;
}
