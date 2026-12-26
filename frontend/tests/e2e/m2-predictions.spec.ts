/** M2: live predictions in the Label tab (08). A fake-backend run "predicts" keypoint 0 on
 * the barcode's bright pixel of the frame it decoded itself, so a diamond drawn on that pixel
 * proves the frame, the coordinates and the overlay all line up. Then accept with `v` (labels
 * win, the threshold holds, one undo step), step to a looked-ahead frame, and drag a diamond. */
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {expect, test, type APIRequestContext} from '@playwright/test';
import {brightPixel} from './barcode';
import {find, saved, setUp} from './project';
import {screenOf} from './view';

async function trainedRun(request: APIRequestContext): Promise<string> {
  const install = await request.post('/api/backends/fake/install', {data: {}});
  expect([202, 409]).toContain(install.status());
  await expect.poll(async () => (await (await request.get('/api/backends/fake')).json()).state, {timeout: 120_000}).toBe('ready');
  const snapshot = await (await request.post('/api/datasets', {data: {name: 'p', split: {strategy: 'random_frame', unit: 'moment', test_fraction: 0.2}}})).json();
  const run = await request.post('/api/runs', {
    data: {snapshot_id: snapshot.snapshot_id, backend: 'fake', config: {epochs: 1}, confirm_warnings: true},
  });
  expect(run.status(), await run.text()).toBe(202);
  const {run: record, job} = await run.json();
  await expect.poll(async () => (await (await request.get(`/api/jobs/${job.job_id}`)).json()).state, {timeout: 60_000}).toBe('succeeded');
  return record.run_id;
}

test('M2: live predictions, accept, look-ahead, drag to accept', async ({page, request}, testInfo) => {
  const {groupId, keypointIds, videoIds} = await setUp(request, 'M2 predictions');
  const nose = keypointIds.nose!;
  const ear = keypointIds.left_ear!;
  const tail = keypointIds.tail_base!;
  const observations = [];
  for (let frame = 0; frame < 40; frame += 4) {
    for (const video_id of videoIds) {
      for (const keypoint_id of [nose, ear, tail]) observations.push({video_id, frame_index: frame, keypoint_id, x: 30, y: 40});
    }
  }
  expect((await request.put('/api/labels/observations', {data: {observations}})).ok()).toBeTruthy();
  const runId = await trainedRun(request);
  const cam0 = videoIds[0]!;
  // A label the model must not replace: the ear on frame 10 of the first view.
  await request.put('/api/labels/observations', {data: {observations: [{video_id: cam0, frame_index: 10, keypoint_id: ear, x: 5, y: 6}]}});

  await page.goto(`/label/${groupId}?frame=10`);
  await page.getByLabel('Predict with').selectOption(runId);
  const bar = page.getByRole('region', {name: 'Predictions'});
  await expect(bar.getByText(/Model ready/)).toBeVisible({timeout: 60_000});
  const s0 = page.locator('.sc-view-surface').first();
  const diamonds = page.locator('.sc-view-slot').first().locator('[data-prediction]');
  await expect(diamonds).toHaveCount(3);
  const video0 = await (await request.get(`/api/groups/${groupId}`)).json();
  const {width, height} = video0.videos[0];
  const bright = brightPixel(10, width, height);
  const noseDiamond = diamonds.and(page.locator(`[data-prediction="${nose}"]`));
  await expect(noseDiamond).toHaveAttribute('data-x', String(bright.x));
  await expect(noseDiamond).toHaveAttribute('data-y', String(bright.y));
  await page.screenshot({path: testInfo.outputPath('predictions.png')});

  // v: accept this view's predictions. The ear keeps its label; the tail (35%) is below 0.6.
  await page.locator('.sc-views').click({position: {x: 2, y: 2}});
  await page.keyboard.press('v');
  await expect(bar).toContainText('Accepted 1 point · kept 1 existing label · 1 below the threshold');
  let obs = await saved(request, groupId, 10);
  expect(find(obs, cam0, nose)).toMatchObject({x: bright.x, y: bright.y, visibility: 'visible'});
  expect(find(obs, cam0, ear)).toMatchObject({x: 5, y: 6});
  expect(find(obs, cam0, tail)).toBeUndefined();
  const accepted = page.locator('.sc-view-slot').first().locator(`.sc-markers [data-keypoint="${nose}"]`);
  await expect(accepted).toBeVisible();
  await page.keyboard.press('ControlOrMeta+z');
  await expect.poll(async () => find(await saved(request, groupId, 10), cam0, nose)).toBeUndefined();

  // The next frame was predicted ahead: its diamonds show on the bright pixel of frame 11.
  await page.keyboard.press('d');
  await expect(page).toHaveURL(/frame=11/);
  const next = brightPixel(11, width, height);
  await expect(noseDiamond).toHaveAttribute('data-x', String(next.x));

  // Drag the tail's diamond: accepted where it is dropped, even below the threshold.
  const tailDiamond = diamonds.and(page.locator(`[data-prediction="${tail}"]`));
  const from = await screenOf(s0, {x: Number(await tailDiamond.getAttribute('data-x')), y: Number(await tailDiamond.getAttribute('data-y'))});
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(from.x + 15, from.y + 10, {steps: 5});
  await page.mouse.move(from.x + 30, from.y + 20, {steps: 5});
  await page.mouse.up();
  await expect.poll(async () => find(await saved(request, groupId, 11), cam0, tail)?.visibility).toBe('visible');
  obs = await saved(request, groupId, 11);
  expect(find(obs, cam0, tail)!.x).toBeGreaterThan(Number(await tailDiamond.getAttribute('data-x')));
  expect(find(obs, cam0, nose)).toBeUndefined(); // only the dragged one

  // Shift+V: every view of the moment.
  await page.keyboard.press('Shift+V');
  await expect.poll(async () => (await saved(request, groupId, 11)).filter((o) => o.keypoint_id === nose).length).toBe(videoIds.length);

  // Whole videos, every 5th frame: the confidence strip under the timeline fills in.
  const strip = page.locator('.sc-confidence-strip');
  // The frames seen and looked ahead so far.
  await expect.poll(async () => Number(await strip.getAttribute('data-predicted'))).toBeGreaterThan(0);
  await bar.getByRole('button', {name: 'Predict entire videos…'}).click();
  const dialog = page.getByRole('dialog', {name: 'Predict entire videos'});
  await dialog.getByRole('combobox', {name: 'Frames', exact: true}).selectOption('5');
  await dialog.getByRole('combobox', {name: 'Pace', exact: true}).selectOption('full');
  await dialog.getByRole('button', {name: 'Start'}).click();
  await expect(dialog).toHaveCount(0);
  const frameCount = video0.videos[0].frame_count as number;
  await expect.poll(async () => Number(await strip.getAttribute('data-predicted')), {timeout: 60_000}).toBeGreaterThanOrEqual(Math.ceil(frameCount / 5));
  // The fake is unsure of the tail on every frame: 2 of 3 keypoints over 0.6 is amber, not red.
  await expect(strip).toHaveAttribute('data-low', '0');
  await page.screenshot({path: testInfo.outputPath('whole-videos.png'), clip: {x: 0, y: 80, width: 1400, height: 120}});
  await expect(bar.getByRole('button', {name: 'Predict entire videos…'})).toBeVisible();

  // Export them in DeepLabCut's layout: a row for every frame, the nose on frame 10's bright pixel.
  await bar.getByRole('button', {name: 'Export predictions…'}).click();
  const exportDialog = page.getByRole('dialog', {name: 'Export predictions'});
  await exportDialog.getByRole('combobox', {name: 'Format', exact: true}).selectOption('dlc_csv');
  await exportDialog.getByRole('button', {name: 'Export', exact: true}).click();
  await expect(exportDialog.getByText(/Exported \d+ frames to:/)).toBeVisible({timeout: 30_000});
  const folder = (await exportDialog.locator('code').textContent())!;
  const manifest = JSON.parse(readFileSync(join(folder, 'manifest.json'), 'utf8'));
  expect(manifest.format).toBe('dlc_csv');
  expect(manifest.run.run_id).toBe(runId);
  const csv = readFileSync(join(folder, manifest.videos[0].file), 'utf8').trim().split('\n');
  expect(csv[0]).toMatch(/^scorer,SkellyClicker_/);
  expect(csv[1]).toMatch(/^bodyparts,nose,nose,nose,/);
  expect(csv[2]).toMatch(/^coords,x,y,likelihood,/);
  expect(csv).toHaveLength(3 + frameCount);
  expect(csv[3 + 10]!.split(',').slice(0, 3)).toEqual(['10', bright.x.toFixed(1), bright.y.toFixed(1)]);
  await page.screenshot({path: testInfo.outputPath('export.png')});
  await exportDialog.getByRole('button', {name: 'Close', exact: true}).click();

  // Suggestions: the fake is unsure of the tail (35%) everywhere, so every predicted frame is a
  // low-confidence candidate. Take 5, at least 10 frames apart, and queue them.
  await bar.getByRole('button', {name: 'Suggest frames…'}).click();
  const suggest = page.getByRole('dialog', {name: 'Suggest frames to label'});
  await suggest.getByRole('spinbutton', {name: 'At most', exact: true}).fill('5');
  await suggest.getByRole('spinbutton', {name: 'At most', exact: true}).press('Enter'); // ValueSelector commits on Enter or blur
  const rows = suggest.getByRole('list', {name: 'Suggested frames'}).getByRole('button');
  await expect(rows).toHaveCount(5);
  await expect(rows.first()).toContainText('1 of 3 keypoints unsure (lowest: tail_base 35%)');
  await page.screenshot({path: testInfo.outputPath('suggest.png')});
  const picked = await rows.evaluateAll((els) => els.map((el) => [el.getAttribute('data-video'), Number(el.getAttribute('data-frame'))] as const));
  await suggest.getByRole('button', {name: 'Add 5 frames to the to-label queue'}).click();
  await expect(suggest.getByText('Added 5 frames.', {exact: false})).toBeVisible();
  const queue = await (await request.get(`/api/labels/queue?group_id=${groupId}`)).json();
  expect(queue.filter((q: {source: string}) => q.source === 'low_confidence').map((q: {video_id: string; frame_index: number}) => [q.video_id, q.frame_index]).sort())
    .toEqual([...picked].sort());
  // The list moves on to frames not queued yet; a click shows that frame.
  await expect.poll(async () => (await rows.first().getAttribute('data-frame')) !== String(picked[0]![1])).toBe(true);
  const target = Number(await rows.first().getAttribute('data-frame'));
  await rows.first().click();
  await expect(suggest).toHaveCount(0);
  await expect(page).toHaveURL(new RegExp(`frame=${target}(&|$)`));
  // Shift+G: the next queued frame.
  await page.locator('.sc-views').click({position: {x: 2, y: 2}});
  const queuedFrames = picked.map(([, f]) => f).sort((x, y) => x - y);
  const after = queuedFrames.find((f) => f > target) ?? null;
  await page.keyboard.press('Shift+G');
  if (after !== null) await expect(page).toHaveURL(new RegExp(`frame=${after}(&|$)`));

  // Off: no diamonds.
  await page.getByLabel('Predict with').selectOption('');
  await expect(page.locator('[data-prediction]')).toHaveCount(0);
});
