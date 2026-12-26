/** M1: importing the original app's labels CSV + tracked_points.json into a group, from the
 * Project page: dry run, changing a point match, conflicts, apply, and one undo. */
import {mkdtempSync, writeFileSync} from 'node:fs';
import {basename, join} from 'node:path';
import {expect, test} from '@playwright/test';
import {fixtures, find, saved, setUp} from './project';

test('M1: import labels from the original app', async ({page, request}) => {
  const {groupId, keypointIds, videoIds} = await setUp(request, 'M1 import');
  const [v0, v1] = videoIds as [string, string];
  const dir = mkdtempSync(join(process.env.SC_E2E_HOME!, 'legacy-'));
  const [name0, name1] = fixtures.paths.map((p) => basename(p)) as [string, string];
  // The original app's wide format; "Left Ear" matches left_ear by name, "paw" is new.
  const csv = join(dir, 'session_labels.csv');
  writeFileSync(
    csv,
    [
      'video,frame,nose_x,nose_y,Left Ear_x,Left Ear_y,paw_x,paw_y',
      `${name0},5,100.0,50.0,110.0,55.0,,`,
      `${name0},6,,,,,,`,
      `${name1},5,30.0,40.0,,,20.0,25.0`,
      `${name1},12,31.0,41.0,32.0,42.0,33.0,43.0`,
    ].join('\n') + '\n',
  );
  const tracked = join(dir, 'tracked_points.json');
  writeFileSync(tracked, JSON.stringify({tracked_point_names: ['nose', 'Left Ear', 'tail_base', 'paw']}));
  // Already labeled elsewhere: a conflict with the imported nose on v0 frame 5.
  const put = await request.put('/api/labels/observations', {
    data: {observations: [{video_id: v0, frame_index: 5, keypoint_id: keypointIds.nose, x: 7, y: 8}]},
  });
  expect(put.ok()).toBeTruthy();

  await page.goto('/project');
  await page.getByRole('button', {name: 'Import labels…'}).click();
  const dialog = page.getByRole('dialog', {name: 'Import Labels from the Original SkellyClicker'});
  await dialog.getByRole('textbox', {name: 'Labels CSV'}).fill(csv);
  await dialog.getByRole('textbox', {name: 'tracked_points.json'}).fill(tracked);
  await dialog.getByRole('button', {name: 'Check', exact: true}).click();

  const summary = dialog.locator('.sc-import-review .sc-import-summary');
  // nose+ear (v0 f5; nose conflicts, kept) + nose+paw (v1 f5) + 3 at v1 f12 = 6 of 7.
  await expect(summary).toHaveAttribute('data-observations', '6', {timeout: 30_000});
  await expect(dialog.getByLabel(`Video for ${name0}`)).toHaveValue(v0);
  await expect(dialog.getByLabel(`Video for ${name1}`)).toHaveValue(v1);
  await expect(dialog.getByLabel('Keypoint for Left Ear')).toHaveValue(keypointIds.left_ear!);
  await expect(dialog.getByLabel('Keypoint for paw')).toHaveValue('+new');
  await expect(dialog.getByText('Added to the skeleton: paw.')).toBeVisible();
  await expect(dialog.locator('.sc-import-check')).toHaveAttribute('data-status', /checked|unavailable/);

  // Leave paw out, and replace the conflicting nose: 4 + 1 = 5.
  await dialog.getByLabel('Keypoint for paw').selectOption({label: "Don't import"});
  await expect(summary).toHaveAttribute('data-observations', '4');
  await dialog.getByRole('combobox', {name: 'Points labeled here already'}).selectOption('replace');
  await expect(summary).toHaveAttribute('data-observations', '5');

  await dialog.getByRole('button', {name: 'Import 5 points'}).click();
  await expect(dialog.getByText('Imported 5 points on 3 frames.')).toBeVisible({timeout: 30_000});

  const f5 = await saved(request, groupId, 5);
  expect(find(f5, v0, keypointIds.nose!)).toMatchObject({x: 100, y: 50, origin: 'imported'});
  expect(find(f5, v0, keypointIds.left_ear!)).toMatchObject({x: 110, y: 55});
  expect(find(f5, v1, keypointIds.nose!)).toMatchObject({x: 30, y: 40});
  expect((await saved(request, groupId, 12)).length).toBe(2);
  const skeleton = await (await request.get('/api/project/skeleton')).json();
  expect(skeleton.keypoints.map((k: {name: string}) => k.name)).toEqual(['nose', 'left_ear', 'tail_base']);
  // The group list shows the new labeled frames.
  await dialog.getByRole('button', {name: 'Close', exact: true}).click();
  await expect(page.locator('.sc-group').getByText('3 labeled')).toBeVisible();

  // One undo takes the whole import back; the earlier nose returns.
  await page.goto(`/label/${groupId}?frame=5`);
  await expect(page.locator('.sc-view-slot').first()).toBeVisible();
  await page.keyboard.press('ControlOrMeta+z');
  await expect.poll(async () => find(await saved(request, groupId, 5), v0, keypointIds.nose!)?.x).toBe(7);
  expect((await saved(request, groupId, 12)).length).toBe(0);
});
