/** M1 step 2: place, move, clear, mark and undo points in the browser; every edit is saved
 * at once (checked through the API) and lands on the exact pixel clicked. The project is set
 * up through the API; all labeling goes through the UI. */
import {expect, test, type Locator, type Page} from '@playwright/test';
import {brightPixel} from './barcode';
import {find, saved, setUp} from './project';
import {screenOf, shoot, transformOf, type SurfaceShot} from './view';

/** RGB of the screen pixels within `radius` of stored point p (a marker must leave them alone). */
function around(shot: SurfaceShot, p: {x: number; y: number}, radius: number): number[] {
  const cx = Math.floor((p.x + 0.5) * shot.s + shot.tx);
  const cy = Math.floor((p.y + 0.5) * shot.s + shot.ty);
  const out: number[] = [];
  for (let dy = -radius; dy <= radius; dy++) {
    for (let dx = -radius; dx <= radius; dx++) {
      const i = ((cy + dy) * shot.width + cx + dx) * 4;
      out.push(shot.data[i]!, shot.data[i + 1]!, shot.data[i + 2]!);
    }
  }
  return out;
}

async function clickAt(page: Page, surface: Locator, p: {x: number; y: number}, button: 'left' | 'right' = 'left') {
  const at = await screenOf(surface, p);
  await page.mouse.click(at.x, at.y, {button});
}

test('M1: label points that save at once, land on the clicked pixel, and undo', async ({page, request}, testInfo) => {
  const {groupId, keypointIds, videoIds} = await setUp(request, 'M1 labeling');
  const [cam0, cam1, cam2] = videoIds as [string, string, string];
  const nose = keypointIds.nose!;
  const ear = keypointIds.left_ear!;
  const tail = keypointIds.tail_base!;
  const frame = 20;

  await page.goto(`/label/${groupId}?frame=${frame}`);
  const surfaces = page.locator('.sc-view-surface');
  await expect(surfaces).toHaveCount(3);
  const s0 = surfaces.nth(0);
  const s1 = surfaces.nth(1);
  const s2 = surfaces.nth(2);
  await expect(s0).toHaveAttribute('data-frame-index', String(frame));
  const rail = page.locator('.sc-rail');
  await expect(rail.locator('.sc-keypoint.is-active')).toHaveAttribute('data-keypoint', nose);
  await expect(page.locator('.sc-save-status')).toHaveText('Saved');

  // Click places the active keypoint, then auto-advance moves to the next one (shared by all views).
  const unmarked = await shoot(page, s0);
  await clickAt(page, s0, {x: 100, y: 200});
  const marker0 = s0.locator(`.sc-markers [data-keypoint="${nose}"]`);
  await expect(marker0).toBeVisible();
  // The marker is an open reticle: the pixels at and right around the point are not covered.
  await page.mouse.move(0, 0);
  expect(around(await shoot(page, s0), {x: 100, y: 200}, 2)).toEqual(around(unmarked, {x: 100, y: 200}, 2));
  const mark = await screenOf(s0, {x: 100, y: 200});
  await page.screenshot({path: testInfo.outputPath('marker.png'), clip: {x: mark.x - 40, y: mark.y - 30, width: 110, height: 60}});
  await expect(rail.locator('.sc-keypoint.is-active')).toHaveAttribute('data-keypoint', ear);
  await clickAt(page, s1, {x: 300, y: 150});
  await expect(rail.locator('.sc-keypoint.is-active')).toHaveAttribute('data-keypoint', tail);
  await expect.poll(async () => (await saved(request, groupId, frame)).length).toBe(2);
  let obs = await saved(request, groupId, frame);
  const placed = find(obs, cam0, nose)!;
  // One screen pixel is 1/s image pixels at the fitted zoom.
  const fitScale = (await transformOf(s0)).s;
  expect(Math.abs(placed.x! - 100)).toBeLessThanOrEqual(1 / fitScale);
  expect(Math.abs(placed.y! - 200)).toBeLessThanOrEqual(1 / fitScale);
  expect(find(obs, cam1, ear)).toMatchObject({visibility: 'visible'});
  await expect(page.locator('.sc-save-status')).toHaveText('Saved');

  // Drag a marker to move it; the dragged keypoint becomes active.
  const from = await screenOf(s0, {x: placed.x!, y: placed.y!});
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(from.x + 20, from.y + 10, {steps: 5});
  await page.mouse.move(from.x + 40, from.y + 30, {steps: 5});
  await page.mouse.up();
  await expect(rail.locator('.sc-keypoint.is-active')).toHaveAttribute('data-keypoint', nose);
  await expect.poll(async () => find(await saved(request, groupId, frame), cam0, nose)?.x).toBeCloseTo(placed.x! + 40 / fitScale, 0);
  obs = await saved(request, groupId, frame);
  expect(find(obs, cam0, nose)!.y).toBeCloseTo(placed.y! + 30 / fitScale, 0);
  expect(obs).toHaveLength(2); // a move, not a new point

  // Right click clears the active keypoint in that view; undo brings it back, redo clears again.
  await clickAt(page, s0, {x: 500, y: 400}, 'right');
  await expect(marker0).toHaveCount(0);
  await expect.poll(async () => find(await saved(request, groupId, frame), cam0, nose)).toBeUndefined();
  await page.keyboard.press('ControlOrMeta+z');
  await expect(marker0).toBeVisible();
  await expect.poll(async () => find(await saved(request, groupId, frame), cam0, nose)).toBeDefined();
  await page.keyboard.press('ControlOrMeta+Shift+z');
  await expect(marker0).toHaveCount(0);
  await expect.poll(async () => find(await saved(request, groupId, frame), cam0, nose)).toBeUndefined();

  // `x` marks the active keypoint absent in the active view; `o` toggles occluded.
  await s2.hover({position: {x: 10, y: 10}});
  await page.keyboard.press('x'); // nose absent in cam_2, then auto-advance to left_ear
  await expect(s2.locator(`.sc-view-notes [data-keypoint="${nose}"]`)).toBeVisible();
  await expect(rail.locator('.sc-keypoint.is-active')).toHaveAttribute('data-keypoint', ear);
  await expect.poll(async () => find(await saved(request, groupId, frame), cam2, nose)?.visibility).toBe('absent');
  await s1.hover({position: {x: 10, y: 10}});
  await page.keyboard.press('o'); // left_ear in cam_1 -> occluded
  await expect.poll(async () => find(await saved(request, groupId, frame), cam1, ear)?.visibility).toBe('occluded');
  await expect(rail.locator(`[data-keypoint="${ear}"]`)).toHaveAttribute('data-state', 'occluded');

  // `w`/`s` step through keypoints, wrapping.
  await page.keyboard.press('w');
  await expect(rail.locator('.sc-keypoint.is-active')).toHaveAttribute('data-keypoint', nose);
  await page.keyboard.press('w');
  await expect(rail.locator('.sc-keypoint.is-active')).toHaveAttribute('data-keypoint', tail);
  await rail.locator(`[data-keypoint="${nose}"]`).click();
  await expect(rail.locator('.sc-keypoint.is-active')).toHaveAttribute('data-keypoint', nose);

  // Labels belong to their frame: the next frame is empty, and coming back shows them again.
  await page.locator('.sc-views').click({position: {x: 2, y: 2}});
  await page.keyboard.press('d');
  await expect(s0).toHaveAttribute('data-frame-index', String(frame + 1));
  await expect(page.locator('.sc-markers [data-keypoint]')).toHaveCount(0);
  await page.keyboard.press('a');
  await expect(s1.locator(`.sc-markers [data-keypoint="${ear}"]`)).toBeVisible();

  // Precision: zoomed far in, a click on the bright pixel stores that pixel's center.
  const bright = brightPixel(frame, 640, 480);
  let at = await screenOf(s2, bright);
  await page.mouse.move(at.x, at.y);
  for (let i = 0; i < 30; i++) await page.keyboard.press('e');
  await expect.poll(async () => (await transformOf(s2)).s).toBeGreaterThan(8);
  await clickAt(page, s2, bright); // nose in cam_2: absent -> placed
  await expect.poll(async () => find(await saved(request, groupId, frame), cam2, nose)?.visibility).toBe('visible');
  const exact = find(await saved(request, groupId, frame), cam2, nose)!;
  expect(Math.abs(exact.x! - bright.x)).toBeLessThan(0.1);
  expect(Math.abs(exact.y! - bright.y)).toBeLessThan(0.1);
  await expect(s2.locator(`.sc-view-notes [data-keypoint="${nose}"]`)).toHaveCount(0);
  await page.screenshot({path: testInfo.outputPath('labeled-zoomed.png')});
  await page.keyboard.press('r');

  // Everything survives a reload (it was saved, not just drawn).
  await page.reload();
  await expect(s1.locator(`.sc-markers [data-keypoint="${ear}"]`)).toBeVisible();
  await expect(s2.locator(`.sc-markers [data-keypoint="${nose}"]`)).toBeVisible();
  await expect(page.locator('.sc-markers [data-keypoint]')).toHaveCount(2);
  await page.screenshot({path: testInfo.outputPath('labeled.png')});
});
