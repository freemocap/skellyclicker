/** M1 step 4: Grid / Focus / Single layouts, remembered per group with the overlay toggles and
 * image adjustments; unsynchronized groups step each video on its own. */
import {expect, test, type Page} from '@playwright/test';
import {addGroup, fixtures, saved, setUp} from './project';
import {screenOf} from './view';

const shownSlots = (page: Page) => page.locator('.sc-view-slot:not([hidden])');
const area = async (page: Page, videoId: string) => {
  const b = (await page.locator(`.sc-view-slot[style] .sc-view[data-video-id="${videoId}"] .sc-view-surface`).boundingBox())!;
  return b.width * b.height;
};
const activeId = (page: Page) => page.locator('.sc-view.is-active').getAttribute('data-video-id');

test('M1: layouts in a synchronized group, remembered per group', async ({page, request}, testInfo) => {
  const {groupId, videoIds} = await setUp(request, 'M1 layouts');
  await page.goto(`/label/${groupId}?frame=30`);
  const layout = page.getByRole('radiogroup', {name: 'Layout'});

  // Grid (the default for a synchronized group): every view, all the same size.
  await expect(layout.getByRole('radio', {name: 'Grid'})).toHaveAttribute('aria-checked', 'true');
  await expect(shownSlots(page)).toHaveCount(3);
  for (const s of await page.locator('.sc-view-surface').all()) await expect(s).toHaveAttribute('data-frame-index', '30');

  // Focus: the active view large, the others thumbnails. Pointing at a thumbnail doesn't
  // switch views; clicking one does, and doesn't place a point.
  await page.locator('.sc-view-surface').nth(1).hover();
  await expect.poll(() => activeId(page)).toBe(videoIds[1]);
  await layout.getByRole('radio', {name: 'Focus'}).click();
  await expect(shownSlots(page)).toHaveCount(3);
  await expect(page.locator('.sc-view-slot.is-thumbnail')).toHaveCount(2);
  await expect.poll(async () => (await area(page, videoIds[1]!)) > 4 * (await area(page, videoIds[0]!))).toBe(true);
  const thumb = page.locator(`.sc-view[data-video-id="${videoIds[2]}"] .sc-view-surface`);
  await thumb.hover();
  await page.waitForTimeout(150);
  expect(await activeId(page)).toBe(videoIds[1]);
  await thumb.click();
  await expect.poll(() => activeId(page)).toBe(videoIds[2]);
  await expect.poll(async () => (await area(page, videoIds[2]!)) > 4 * (await area(page, videoIds[1]!))).toBe(true);
  expect(await saved(request, groupId, 30)).toEqual([]);
  await page.screenshot({path: testInfo.outputPath('focus.png')});

  // Single: one view and a view picker; Tab moves through the views at the same frame.
  await layout.getByRole('radio', {name: 'Single'}).click();
  await expect(shownSlots(page)).toHaveCount(1);
  const tabs = page.getByRole('tablist', {name: 'Views'});
  await expect(tabs.getByRole('tab')).toHaveCount(3);
  await expect(tabs.getByRole('tab', {selected: true})).toHaveAttribute('data-video-id', videoIds[2]!);
  await page.keyboard.press('Tab');
  await expect(tabs.getByRole('tab', {selected: true})).toHaveAttribute('data-video-id', videoIds[0]!);
  await expect(shownSlots(page).locator('.sc-view-surface')).toHaveAttribute('data-frame-index', '30');
  await tabs.getByRole('tab').nth(1).click();
  await expect(shownSlots(page).locator('.sc-view')).toHaveAttribute('data-video-id', videoIds[1]!);
  await expect(shownSlots(page).locator('.sc-view-surface')).toHaveAttribute('data-frame-index', '30');
  await page.screenshot({path: testInfo.outputPath('single.png')});

  // ` cycles the layout: Single → Grid → Focus.
  await page.keyboard.press('Backquote');
  await expect(layout.getByRole('radio', {name: 'Grid'})).toHaveAttribute('aria-checked', 'true');
  await page.keyboard.press('Backquote');
  await expect(layout.getByRole('radio', {name: 'Focus'})).toHaveAttribute('aria-checked', 'true');

  // Remembered for this group: layout, active view, names toggle and adjustments.
  await page.keyboard.press('n');
  await page.keyboard.press('2');
  await expect(page.locator('.sc-view-badges', {hasText: 'Adjusted display'})).toHaveCount(3);
  await page.reload();
  await expect(layout.getByRole('radio', {name: 'Focus'})).toHaveAttribute('aria-checked', 'true');
  await expect.poll(() => activeId(page)).toBe(videoIds[1]);
  await expect(page.locator('.sc-view-badges', {hasText: 'Adjusted display'})).toHaveCount(3);
  await expect(page.getByRole('checkbox', {name: /names/i})).not.toBeChecked();

  // Another group starts from the defaults.
  const other = await addGroup(request, 'synchronized', fixtures.paths.slice(0, 2));
  await page.goto(`/label/${other.groupId}?frame=5`);
  await expect(layout.getByRole('radio', {name: 'Grid'})).toHaveAttribute('aria-checked', 'true');
  await expect(page.locator('.sc-view-badges', {hasText: 'Adjusted display'})).toHaveCount(0);
});

test('M1: an unsynchronized group steps each video on its own', async ({page, request}, testInfo) => {
  const {keypointIds} = await setUp(request, 'M1 unsynchronized');
  const {groupId, videoIds} = await addGroup(request, 'unsynchronized', fixtures.paths.slice(0, 2));
  const [a, b] = videoIds as [string, string];
  await page.goto(`/label/${groupId}`);
  const layout = page.getByRole('radiogroup', {name: 'Layout'});
  const tabs = page.getByRole('tablist', {name: 'Views'});
  const frameBox = page.getByRole('spinbutton');
  const surfaceOf = (id: string) => page.locator(`.sc-view[data-video-id="${id}"] .sc-view-surface`);

  // Single by default; the picker shows each video's own frame.
  await expect(layout.getByRole('radio', {name: 'Single'})).toHaveAttribute('aria-checked', 'true');
  await expect(shownSlots(page)).toHaveCount(1);
  await expect(surfaceOf(a)).toHaveAttribute('data-frame-index', '0');
  for (let i = 0; i < 3; i++) await page.keyboard.press('d');
  await expect(frameBox).toHaveValue('3');
  await expect(page).toHaveURL(new RegExp(`video=${a}`));

  // Switching video moves the slider to that video's frame; each keeps its own.
  await tabs.locator(`[data-video-id="${b}"]`).click();
  await expect(frameBox).toHaveValue('0');
  await page.keyboard.press('d');
  await expect(surfaceOf(b)).toHaveAttribute('data-frame-index', '1');
  await expect(tabs.locator(`[data-video-id="${a}"]`)).toContainText('3');
  await page.keyboard.press('Shift+Tab');
  await expect(frameBox).toHaveValue('3');
  await expect(surfaceOf(a)).toHaveAttribute('data-frame-index', '3');

  // Grid: both shown, each at its own frame; pointing at the other view doesn't take the slider.
  await layout.getByRole('radio', {name: 'Grid'}).click();
  await expect(shownSlots(page)).toHaveCount(2);
  await expect(surfaceOf(a)).toHaveAttribute('data-frame-index', '3');
  await expect(surfaceOf(b)).toHaveAttribute('data-frame-index', '1');
  await surfaceOf(b).hover();
  await page.waitForTimeout(150);
  await expect(frameBox).toHaveValue('3');

  // A click in B places the point on B's own frame (within 0.1 px: rounded), and makes B the slider's video.
  const at = await screenOf(surfaceOf(b), {x: 100, y: 120});
  await page.mouse.click(at.x, at.y);
  await expect(frameBox).toHaveValue('1');
  await expect.poll(async () => (await saved(request, groupId, 1)).map((o) => [o.video_id, o.keypoint_id, Math.round(o.x!), Math.round(o.y!)])).toEqual([
    [b, keypointIds.nose, 100, 120],
  ]);
  expect(await saved(request, groupId, 3)).toEqual([]);
  await page.screenshot({path: testInfo.outputPath('unsynchronized-grid.png')});

  // Reopening the group returns to the same video and frames (once the position is saved).
  await expect
    .poll(async () => {
      const projects = (await (await request.get('/api/state/user')).json()).projects as Record<string, {last_group_id: string; last_frame_index: number}>;
      return Object.values(projects).some((p) => p.last_group_id === groupId && p.last_frame_index === 1);
    })
    .toBe(true);
  await page.goto('/label');
  await expect(frameBox).toHaveValue('1');
  await expect(surfaceOf(b)).toHaveAttribute('data-frame-index', '1');
  await expect(surfaceOf(a)).toHaveAttribute('data-frame-index', '3');
});
