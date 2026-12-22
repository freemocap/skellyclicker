/** Importing a DeepLabCut project from the Project page (01 §Importers): one labeled-data
 * folder goes on the project's video whose frames it shows, the other (its video gone)
 * becomes an image set, which then opens in the labeling workspace. */
import {mkdirSync, mkdtempSync, writeFileSync} from 'node:fs';
import {basename, extname, join} from 'node:path';
import {expect, test} from '@playwright/test';
import {fixtures, setUp} from './project';

const BODYPARTS = ['nose', 'left_ear', 'tail_base'];

function collectedData(folder: string, rows: [string, number[]][]): string {
  const lines = [
    ['scorer', '', '', ...BODYPARTS.flatMap(() => ['human', 'human'])],
    ['bodyparts', '', '', ...BODYPARTS.flatMap((b) => [b, b])],
    ['coords', '', '', ...BODYPARTS.flatMap(() => ['x', 'y'])],
    ...rows.map(([image, values]) => ['labeled-data', folder, image, ...values.map((v) => (Number.isNaN(v) ? '' : String(v)))]),
  ];
  return lines.map((l) => l.join(',')).join('\n') + '\n';
}

test('M2: import a DeepLabCut project, with a lost video as an image set', async ({page, request}) => {
  const {videoIds, keypointIds} = await setUp(request, 'DLC import');
  const v0 = videoIds[0]!;
  const stem = basename(fixtures.paths[0]!, extname(fixtures.paths[0]!));
  const root = join(mkdtempSync(join(process.env.SC_E2E_HOME!, 'dlc-')), 'mouse-me-2026-12-22');
  const frame = async (vid: string, i: number) =>
    Buffer.from(await (await request.get(`/api/videos/${vid}/frames/${i}?format=png`)).body());

  // A folder named after the first video, with its frames 4 and 9.
  mkdirSync(join(root, 'labeled-data', stem), {recursive: true});
  for (const i of [4, 9]) writeFileSync(join(root, 'labeled-data', stem, `img${String(i).padStart(3, '0')}.png`), await frame(v0, i));
  writeFileSync(join(root, 'labeled-data', stem, 'CollectedData_human.csv'), collectedData(stem, [
    ['img004.png', [100, 50, 110, 55, 120, 60]],
    ['img009.png', [101, 51, NaN, NaN, 121, 61]],
  ]));
  // A folder whose video is gone: three pictures, two labeled.
  mkdirSync(join(root, 'labeled-data', 'lost_cam'));
  for (const [n, i] of [[1, 2], [2, 7], [3, 20]] as const) writeFileSync(join(root, 'labeled-data', 'lost_cam', `img${n}.png`), await frame(videoIds[1]!, i));
  writeFileSync(join(root, 'labeled-data', 'lost_cam', 'CollectedData_human.csv'), collectedData('lost_cam', [
    ['img2.png', [30, 40, 31, 41, 32, 42]],
    ['img3.png', [33, 43, 34, 44, 35, 45]],
  ]));
  writeFileSync(join(root, 'config.yaml'), [
    'Task: mouse', 'scorer: human', 'multianimalproject: false', 'engine: pytorch',
    'video_sets:', `  /old/disk/${stem}.mp4:`, '    crop: 0, 640, 0, 480', '  /old/disk/lost_cam.mp4:', '    crop: 0, 640, 0, 480',
    'bodyparts:', ...BODYPARTS.map((b) => `- ${b}`), 'skeleton: []', 'iteration: 0', '',
  ].join('\n'));

  await page.goto('/project');
  await page.getByRole('button', {name: 'Import DeepLabCut project…'}).click();
  const dialog = page.getByRole('dialog', {name: 'Import a DeepLabCut Project'});
  await dialog.getByRole('textbox', {name: 'DeepLabCut project'}).fill(root);
  await dialog.getByRole('button', {name: 'Check', exact: true}).click();

  const summary = dialog.locator('.sc-import-review .sc-import-summary');
  // 3 + 3 (one absent) on the video, 3 + 3 in the image set.
  await expect(summary).toHaveAttribute('data-observations', '12', {timeout: 60_000});
  await expect(dialog.getByLabel(`Where ${stem} goes`)).toHaveValue(`video:${v0}`);
  await expect(dialog.locator(`[data-dlc-folder="${stem}"]`)).toContainText('2 of 2 images match');
  await expect(dialog.getByLabel('Where lost_cam goes')).toHaveValue('images');
  await expect(dialog.locator('[data-dlc-folder="lost_cam"]')).toContainText('3 in an image set');
  await expect(dialog.getByText('No trained PyTorch model')).toBeVisible();

  await dialog.getByRole('button', {name: 'Import 12 points'}).click();
  await expect(dialog.getByText('Imported 12 points on 4 frames.')).toBeVisible({timeout: 60_000});

  const labels = await (await request.get(`/api/labels?video_id=${v0}`)).json();
  const at = (f: number, k: string) => labels.observations.find((o: {frame_index: number; keypoint_id: string}) => o.frame_index === f && o.keypoint_id === k);
  expect(at(4, keypointIds.nose!)).toMatchObject({x: 100, y: 50, origin: 'imported'});
  expect(at(9, keypointIds.left_ear!)).toMatchObject({visibility: 'absent'});

  // The image set: in a new group, labeled like a video.
  await dialog.getByRole('button', {name: 'Label this group'}).click();
  await expect(page).toHaveURL(/\/label\//);
  await expect(page.locator('.sc-view-slot').first()).toBeVisible();
  await page.goto('/project');
  const group = page.locator('.sc-group', {hasText: 'mouse'});
  await expect(group.locator('[data-media="images"]')).toHaveText('Image set · 3 images');
});
