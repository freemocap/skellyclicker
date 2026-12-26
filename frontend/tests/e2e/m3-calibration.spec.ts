/** M3 step 2: import a calibration in the group's dialog (cameras match videos by name, one by
 * hand), then epipolar guides for the active keypoint in the other calibrated views (`t`). */
import {expect, test} from '@playwright/test';
import {execFileSync} from 'node:child_process';
import {mkdtempSync, writeFileSync} from 'node:fs';
import {basename, dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {fixtures, setUp} from './project';

const repo = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');

/** A calibration for the three 640x480 fixture videos: cameras named after the first two
 * videos, the third named "side" (so it must be matched by hand). Also the true pixel of one
 * 3D point in each view. */
function makeCalibration(): {toml: string; pixels: [number, number][]} {
  const names = fixtures.paths.map((p) => basename(p).replace(/\.[^.]+$/, ''));
  const script = `
import json, sys
from skellyclicker.geometry.camera import Camera
from skellyclicker.geometry.testing import camera, camera_toml
names = json.loads(sys.argv[1])
centers = [(2000, 0, 800), (0, 2200, 900), (-1800, -1500, 1000)]
cams = [camera(f"calib_{i}", c, size=(640, 480), f=500, dist=[-0.12, 0.02, 0, 0, 0], name=n)
        for i, (c, n) in enumerate(zip(centers, [names[0], names[1], "side"]))]
point = [[30.0, -40.0, 220.0]]
pixels = [Camera.from_model(c).project(point)[0].tolist() for c in cams]
print(json.dumps({"toml": camera_toml(cams, world=True), "pixels": pixels}))
`;
  const out = execFileSync('uv', ['run', 'python', '-c', script, JSON.stringify(names)], {cwd: repo, encoding: 'utf8'});
  return JSON.parse(out.trim().split('\n').pop()!);
}

test('M3: calibration import, camera match and epipolar guides', async ({page, request}, testInfo) => {
  const {groupId, keypointIds, videoIds} = await setUp(request, 'M3 calibration');
  const {toml, pixels} = makeCalibration();
  const tomlPath = join(mkdtempSync(join(process.env.SC_E2E_HOME!, 'm3-')), 'rec_camera_calibration.toml');
  writeFileSync(tomlPath, toml);

  // Import in the group's Calibration dialog: two views match by name, the third needs a camera.
  await page.goto('/project');
  await page.getByRole('button', {name: 'Calibration…'}).click();
  const dialog = page.locator('.sc-calibration');
  await dialog.getByRole('textbox', {name: 'Calibration file'}).fill(tomlPath);
  await dialog.getByRole('button', {name: 'Import'}).click();
  const row = (i: number) => dialog.locator(`tr[data-video="${videoIds[i]}"]`);
  await expect(row(0)).toHaveAttribute('data-state', 'calibrated');
  await expect(row(1)).toHaveAttribute('data-state', 'calibrated');
  await expect(row(2)).toHaveAttribute('data-state', 'needs_match');
  await expect(dialog.getByText('Not used: calib_2 · side')).toBeVisible();

  // The label workspace says why geometry is off in the third view.
  const nose = keypointIds.nose!;
  const put = await request.put('/api/labels/observations', {
    data: {observations: [{video_id: videoIds[0], frame_index: 30, keypoint_id: nose, x: pixels[0]![0], y: pixels[0]![1]}]},
  });
  expect(put.ok()).toBeTruthy();
  await page.goto(`/label/${groupId}?frame=30`);
  await expect(page.locator('.sc-geometry-off')).toContainText('needs a camera');
  // View 1 shows view 0's curve; view 2 has no camera, so no guides there.
  const curve = (target: number, source: number) =>
    page.locator(`.sc-view[data-video-id="${videoIds[target]}"] [data-epipolar-from="${videoIds[source]}"] polyline`);
  await expect(curve(1, 0).first()).toBeAttached();
  await expect(page.locator(`.sc-view[data-video-id="${videoIds[2]}"] .sc-epipolar`)).toHaveCount(0);

  // Match the third camera by hand: guides appear there too.
  await page.goto('/project');
  await page.getByRole('button', {name: 'Calibration…'}).click();
  await dialog.getByLabel(/^Camera for /).nth(2).selectOption("calib_2");
  await expect(row(2)).toHaveAttribute('data-state', 'calibrated');
  await dialog.getByRole('button', {name: 'Close'}).click();
  await page.goto(`/label/${groupId}?frame=30`);
  await expect(page.locator('.sc-geometry-off')).toHaveCount(0);
  await expect(curve(2, 0).first()).toBeAttached();
  await expect(curve(1, 0).first()).toBeAttached();
  await page.screenshot({path: testInfo.outputPath('epipolar.png')});

  // t hides and shows the guides (remembered with the group's other toggles).
  await page.locator('.sc-view-surface').first().hover();
  await page.keyboard.press('t');
  await expect(page.locator('.sc-epipolar polyline')).toHaveCount(0);
  await page.keyboard.press('t');
  await expect(curve(1, 0).first()).toBeAttached();

  // Removing the calibration turns geometry off.
  expect((await request.delete(`/api/groups/${groupId}/calibration`)).status()).toBe(204);
  await expect(page.locator('.sc-epipolar')).toHaveCount(0);
});

/** README M3 acceptance: click a point in 2 views, see a projection in the third, reopen, and
 * the projection is still shown as a projection. Then `y` accepts it, undo takes it back, and a
 * view placed off the others is flagged. */
test('M3 acceptance: two clicks project into the third view', async ({page, request}, testInfo) => {
  const {groupId, keypointIds, videoIds} = await setUp(request, 'M3 acceptance');
  const {toml, pixels} = makeCalibration();
  const tomlPath = join(mkdtempSync(join(process.env.SC_E2E_HOME!, 'm3-')), 'calibration.toml');
  writeFileSync(tomlPath, toml);
  expect((await request.post(`/api/groups/${groupId}/calibration`, {data: {path: tomlPath}})).ok()).toBeTruthy();
  expect(
    (await request.put(`/api/groups/${groupId}/calibration/assignment`, {data: {assignment: {[videoIds[2]!]: {camera_id: 'calib_2'}}}})).ok(),
  ).toBeTruthy();
  const nose = keypointIds.nose!;
  const surface = (i: number) => page.locator(`.sc-view[data-video-id="${videoIds[i]}"] .sc-view-surface`);
  const projection = (i: number) => page.locator(`.sc-view[data-video-id="${videoIds[i]}"] [data-projection="${nose}"]`);

  await page.goto(`/label/${groupId}?frame=40`);
  await expect(surface(0)).toHaveAttribute('data-frame-index', '40');
  // Click the nose in views 0 and 1 (auto-advance off, so the nose stays active).
  await page.keyboard.press('c');
  for (const i of [0, 1]) {
    await surface(i).hover();
    const at = await screenOfStored(surface(i), pixels[i]!);
    await page.mouse.click(at.x, at.y);
  }
  // The third view shows the projection, near the true position (a click lands on a screen
  // pixel, so allow for the zoom).
  await expect(projection(2)).toBeAttached();
  const px = Number(await projection(2).getAttribute('data-x'));
  const py = Number(await projection(2).getAttribute('data-y'));
  expect(Math.hypot(px - pixels[2]![0], py - pixels[2]![1])).toBeLessThan(3);
  await expect(page.locator(`.sc-keypoint[data-keypoint="${nose}"]`)).toBeVisible();
  await page.screenshot({path: testInfo.outputPath('projection.png')});

  // Reopen: still a projection, not a label.
  await page.reload();
  await expect(projection(2)).toBeAttached();
  const stored = await (await request.get(`/api/labels/moment?group_id=${groupId}&frame=40`)).json();
  expect(stored.views.find((v: {video_id: string}) => v.video_id === videoIds[2]).observations).toEqual([]);

  // y in the third view accepts it as an accepted projection; undo takes it back.
  await surface(2).hover();
  await page.keyboard.press('y');
  await expect(page.locator('.sc-projection-note')).toContainText('Accepted 1 projection');
  await expect(projection(2)).toHaveCount(0);
  await expect(page.locator(`.sc-view[data-video-id="${videoIds[2]}"] .sc-markers [data-keypoint="${nose}"]`)).toBeAttached();
  const after = await (await request.get(`/api/labels/moment?group_id=${groupId}&frame=40`)).json();
  const accepted = after.views.find((v: {video_id: string}) => v.video_id === videoIds[2]).observations[0];
  expect(accepted.origin).toBe('accepted_projection');
  await page.keyboard.press(process.platform === 'darwin' ? 'Meta+z' : 'Control+z');
  await expect(projection(2)).toBeAttached();

  // A third human click 15 px off: its error is shown, and it is the suspect.
  const off = await screenOfStored(surface(2), [pixels[2]![0] + 15, pixels[2]![1] - 12]);
  await surface(2).hover();
  await page.mouse.click(off.x, off.y);
  const error = page.locator(`.sc-keypoint[data-keypoint="${nose}"] .sc-keypoint-error`);
  await expect(error).toHaveClass(/is-suspect/);
  expect(Number(await error.getAttribute('data-error'))).toBeGreaterThan(5);
  await page.screenshot({path: testInfo.outputPath('suspect.png')});

  // The labeled-frame list: an error column (the third view's frame is the suspect) and a
  // filter for frames over the threshold.
  const listRow = (i: number) => page.locator(`.sc-frame-table tr[data-video-id="${videoIds[i]}"][data-frame="40"]`);
  await expect(listRow(2).locator('.sc-frame-error')).toHaveClass(/is-suspect/);
  await page.getByLabel('Error > 5 px').check();
  await expect(page.getByTestId('frame-list-count')).toHaveText('3 frames');
});

/** Reprojection QA: the group's health and worst labels in the Calibration dialog, the error
 * threshold there, and its effect on the labeled-frame list. */
test('M3: reprojection check and error threshold', async ({page, request}, testInfo) => {
  const {groupId, keypointIds, videoIds} = await setUp(request, 'M3 QA');
  const {toml, pixels} = makeCalibration();
  const tomlPath = join(mkdtempSync(join(process.env.SC_E2E_HOME!, 'm3-')), 'calibration.toml');
  writeFileSync(tomlPath, toml);
  expect((await request.post(`/api/groups/${groupId}/calibration`, {data: {path: tomlPath}})).ok()).toBeTruthy();
  expect(
    (await request.put(`/api/groups/${groupId}/calibration/assignment`, {data: {assignment: {[videoIds[2]!]: {camera_id: 'calib_2'}}}})).ok(),
  ).toBeTruthy();
  const nose = keypointIds.nose!;
  // Frames 30, 40, 60, 70: all three views agree. Frame 50: the nose in view 1 is 20 px off.
  // Frame 70: the tail in view 2 is 90 px off (beyond the chart's range: the overflow bin).
  const off = (frame: number, i: number, kp: string) =>
    frame === 50 && i === 1 && kp === nose ? 20 : frame === 70 && i === 2 && kp === keypointIds.tail_base ? 90 : 0;
  const observations = [30, 40, 50, 60, 70].flatMap((frame) =>
    Object.values(keypointIds).flatMap((kp) =>
      [0, 1, 2].map((i) => ({
        video_id: videoIds[i],
        frame_index: frame,
        keypoint_id: kp,
        x: pixels[i]![0] + off(frame, i, kp),
        y: pixels[i]![1],
      })),
    ),
  );
  expect((await request.put('/api/labels/observations', {data: {observations}})).ok()).toBeTruthy();

  await page.goto('/project');
  await page.getByRole('button', {name: 'Calibration…'}).click();
  const qa = page.locator('.sc-reprojection-qa');
  await expect(qa.locator('.sc-calibration-health')).toHaveAttribute('data-health', 'good');
  await expect(qa.locator('.sc-qa-keypoints tr[data-keypoint]')).toHaveCount(3);
  // The distribution chart: a row per keypoint, the outliers counted, the big one in overflow.
  const dist = qa.locator('.sc-error-dist');
  await expect(dist.locator('g[data-keypoint]')).toHaveCount(3);
  await expect(dist.locator(`g[data-keypoint="${nose}"] [data-over]`)).toHaveText('⚠ 3 over');
  await expect(dist.locator(`g[data-keypoint="${keypointIds.tail_base}"] [data-overflow]`)).toBeAttached();
  await expect(dist.locator(`g[data-keypoint="${keypointIds.left_ear}"] [data-over]`)).toHaveText('15 labels');
  const box = (await dist.locator('svg').boundingBox())!;
  await page.mouse.move(box.x + 96 + 4, box.y + 16);
  await expect(dist.locator('.sc-error-dist-tip')).toContainText('· 0–0.5 px · 12 labels');
  const outlier = qa.locator(`.sc-qa-outliers li[data-video="${videoIds[1]}"][data-frame="50"]`);
  await expect(outlier).toContainText('likely this view');
  await qa.getByText('As a table').click();
  await page.screenshot({path: testInfo.outputPath('qa.png')});

  // Raising the threshold clears the outliers (a project setting, saved).
  const threshold = qa.getByRole('spinbutton', {name: 'Error threshold'});
  await threshold.fill('30');
  await threshold.press('Enter');
  await expect(outlier).toHaveCount(0);
  // Only the 90 px tail's moment is still over 30 px.
  await expect(qa.locator(`.sc-qa-outliers li:not([data-keypoint="${keypointIds.tail_base}"])`)).toHaveCount(0);
  await expect(qa.locator('.sc-qa-outliers li').first()).toBeVisible();
  await expect(dist.locator(`g[data-keypoint="${nose}"] [data-over]`)).toHaveText('15 labels');
  expect((await (await request.get('/api/project')).json()).settings.reprojection_threshold_px).toBe(30);
  await threshold.fill('5');
  await threshold.press('Enter');
  await expect(outlier).toBeVisible();

  // The outlier opens the label workspace on that moment with that view active.
  await outlier.getByRole('button').click();
  await expect(page).toHaveURL(new RegExp(`/label/${groupId}\\?frame=50`));
  await expect(page.locator(`.sc-view[data-video-id="${videoIds[1]}"]`)).toHaveClass(/is-active/);
  await expect(page.locator(`.sc-keypoint[data-keypoint="${nose}"] .sc-keypoint-error`)).toHaveClass(/is-suspect/);
  await expect(page.getByTestId('frame-list-count')).toHaveText('15 frames');
  await page.getByLabel('Error > 5 px').check();
  await expect(page.getByTestId('frame-list-count')).toHaveText('6 frames');
  await expect(page.locator('.sc-frame-table tbody tr[data-frame="40"]')).toHaveCount(0);
  await page.screenshot({path: testInfo.outputPath('frames.png')});
});

async function screenOfStored(surface: import('@playwright/test').Locator, p: readonly number[]) {
  const box = (await surface.boundingBox())!;
  const t = await surface.evaluate((el) => ({s: Number(el.dataset.s), tx: Number(el.dataset.tx), ty: Number(el.dataset.ty)}));
  return {x: box.x + (p[0]! + 0.5) * t.s + t.tx, y: box.y + (p[1]! + 0.5) * t.s + t.ty};
}
