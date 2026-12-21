/** M1 step 5: the progress rail (per-view counts, labeled-frame list: filter, sort, jump,
 * CSV), the status lane, Enter (next frame that needs labels) and Shift+X (skip). */
import {readFileSync} from 'node:fs';
import {expect, test, type APIRequestContext} from '@playwright/test';
import {setUp} from './project';

type Row = {video_id: string; frame_index: number; status: string};

async function frameRows(request: APIRequestContext, groupId: string): Promise<Row[]> {
  return ((await (await request.get(`/api/labels/frames?group_id=${groupId}`)).json()) as Row[]).map(({video_id, frame_index, status}) => ({
    video_id,
    frame_index,
    status,
  }));
}

test('M1: progress rail, status lane, Enter and skip', async ({page, request}, testInfo) => {
  const {groupId, keypointIds, videoIds} = await setUp(request, 'M1 progress');
  const [v0, v1] = videoIds as [string, string];
  const obs = (video_id: string, frame_index: number, keypoint_id: string) => ({video_id, frame_index, keypoint_id, x: 50, y: 60});
  // v0: frame 10 in progress (nose only), frame 20 complete. Queue: v1 frame 40.
  const put = await request.put('/api/labels/observations', {
    data: {observations: [obs(v0, 10, keypointIds.nose!), ...Object.values(keypointIds).map((k) => obs(v0, 20, k))]},
  });
  expect(put.ok()).toBeTruthy();
  expect((await request.post(`/api/labels/queue?group_id=${groupId}`, {data: {add: [{video_id: v1, frame_index: 40, source: 'uniform'}]}})).ok()).toBeTruthy();

  await page.goto(`/label/${groupId}?frame=0`);
  const rail = page.getByRole('complementary', {name: 'Progress'});
  const list = rail.getByRole('region', {name: 'Labeled frames'});
  const rows = list.locator('tbody tr');
  await expect(rows).toHaveCount(2);
  const counts = (videoId: string) => rail.locator(`.sc-mini-table tr[data-video-id="${videoId}"]`);
  await expect(counts(v0).locator('[data-count="labeled"]')).toHaveText('2');
  await expect(counts(v0).locator('[data-count="complete"]')).toHaveText('1');
  await expect(counts(v1).locator('[data-count="queued"]')).toHaveText('1');
  const lane = page.locator('.sc-status-lane');
  await expect(lane).toHaveAttribute('data-labeled', '2');
  await expect(lane).toHaveAttribute('data-queued', '1');

  // Enter: the queued frame first, then the one in progress, then back to the queued one.
  await page.locator('.sc-views').click({position: {x: 2, y: 2}});
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/frame=40/);
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/frame=10/);
  await page.screenshot({path: testInfo.outputPath('progress.png')});

  // Shift+X skips the moment's three views as one undo step; again takes the skip off
  // (v0 back to in progress, the unlabeled views back to no status).
  await expect(page.locator('.sc-view-surface').first()).toHaveAttribute('data-frame-index', '10');
  await page.keyboard.press('Shift+X');
  await expect.poll(async () => (await frameRows(request, groupId)).filter((r) => r.frame_index === 10).map((r) => r.status)).toEqual([
    'skipped',
    'skipped',
    'skipped',
  ]);
  await expect(page.locator('.sc-status-chip')).toHaveText('Skipped');
  await expect(rows).toHaveCount(4);
  await page.keyboard.press('ControlOrMeta+z');
  await expect.poll(async () => (await frameRows(request, groupId)).filter((r) => r.frame_index === 10)).toEqual([
    {video_id: v0, frame_index: 10, status: 'in_progress'},
  ]);
  await page.keyboard.press('ControlOrMeta+Shift+z');
  await expect.poll(async () => (await frameRows(request, groupId)).filter((r) => r.frame_index === 10).length).toBe(3);
  // Shift+X toggles from what the view shows: wait until it has the redone status.
  await expect(page.locator('.sc-status-chip')).toHaveText('Skipped');
  await page.keyboard.press('Shift+X');
  await expect.poll(async () => (await frameRows(request, groupId)).filter((r) => r.frame_index === 10)).toEqual([
    {video_id: v0, frame_index: 10, status: 'in_progress'},
  ]);
  await expect(rows).toHaveCount(2);

  // Filters: status, and "missing keypoint" (asked of the backend).
  await list.getByRole('combobox', {name: 'Filter by status'}).selectOption('complete');
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toHaveAttribute('data-frame', '20');
  await list.getByRole('combobox', {name: 'Filter by status'}).selectOption('all');
  await list.getByRole('combobox', {name: 'Filter by missing keypoint'}).selectOption({label: 'Missing left_ear'});
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toHaveAttribute('data-frame', '10');
  await list.getByRole('combobox', {name: 'Filter by missing keypoint'}).selectOption('');

  // Sorted by frame by default; clicking the header reverses it. The current frame's row is
  // marked; clicking a row jumps there.
  await expect(rows.first()).toHaveAttribute('data-frame', '10');
  await list.locator('button[data-sort="frame"]').click();
  await expect(list.locator('th[aria-sort="descending"]')).toHaveCount(1);
  await expect(rows.first()).toHaveAttribute('data-frame', '20');
  await expect(list.locator('tr.is-current')).toHaveAttribute('data-frame', '10');
  await rows.first().click();
  await expect(page).toHaveURL(/frame=20/);
  await expect(list.locator('tr.is-current')).toHaveAttribute('data-frame', '20');
  await expect(page.locator('.sc-view.is-active')).toHaveAttribute('data-video-id', v0);

  // CSV export of what the table shows.
  const download = page.waitForEvent('download');
  await list.getByRole('button', {name: 'Export CSV'}).click();
  const csv = readFileSync(await (await download).path(), 'utf8').trim().split('\n');
  expect(csv[0]).toBe('video_id,view,frame_index,status,keypoints_labeled,keypoints_total,origins,updated_at,note');
  expect(csv.slice(1).map((l) => l.split(',').slice(2, 6))).toEqual([
    ['20', 'complete', '3', '3'],
    ['10', 'in_progress', '1', '3'],
  ]);

  // Clicking the lane seeks; the rail collapses and stays collapsed after a reload.
  const box = (await lane.boundingBox())!;
  await page.mouse.click(box.x + 8 + (box.width - 16) * (75 / 149), box.y + box.height / 2);
  await expect(page).toHaveURL(/frame=75/);
  await page.getByRole('button', {name: 'Frames'}).click();
  await expect(rail).toBeHidden();
  // The pane layout is saved shortly after it changes.
  await expect
    .poll(() => page.evaluate(() => Object.entries(localStorage).find(([k]) => k.includes('skellyclicker.labeling.panes'))?.[1] ?? ''))
    .toMatch(/"layout":\[0[,\]]/);
  await page.reload();
  await expect(page.locator('.sc-view-surface').first()).toHaveAttribute('data-frame-index', '75');
  await expect(rail).toBeHidden();
  await page.getByRole('button', {name: 'Frames'}).click();
  await expect(rail).toBeVisible();
});
