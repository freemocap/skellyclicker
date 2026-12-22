/** M1 step 3: shortcuts come from the action registry and can be remapped in Settings (with
 * reserved-key refusal and conflict warnings); help overlay; flag, labeled-frame jumps, views. */
import {expect, test} from '@playwright/test';
import {setUp} from './project';

test('M1: remap shortcuts, help overlay, flag and labeled-frame navigation', async ({page, request}, testInfo) => {
  const {groupId, keypointIds, videoIds} = await setUp(request, 'M1 shortcuts');
  // Two labeled moments to jump between (f / g).
  for (const frame of [20, 40]) {
    const put = await request.put('/api/labels/observations', {
      data: {observations: [{video_id: videoIds[1], frame_index: frame, keypoint_id: keypointIds.nose, x: 50, y: 60}]},
    });
    expect(put.ok()).toBeTruthy();
  }

  // Settings: bind "Next frame" to P as well.
  await page.goto('/settings');
  const row = (action: string) => page.locator(`.sc-keybinding[data-action="${action}"]`);
  const next = row('frame.next');
  await expect(next.locator('kbd')).toHaveText(['D', '→']);
  await next.getByRole('button', {name: 'Add key'}).click();
  await expect(next.getByRole('button', {name: /Press a key/})).toBeVisible();
  await page.keyboard.press('p');
  await expect(next.locator('kbd')).toHaveText(['D', '→', 'P']);

  // A browser-reserved chord is refused with a reason.
  await next.getByRole('button', {name: 'Add key'}).click();
  await page.keyboard.press('ControlOrMeta+t');
  await expect(next).toContainText('used by the browser');
  await expect(next.locator('kbd')).toHaveCount(3);

  // A chord already in use is added but flagged on both actions; removing it clears the warning.
  await next.getByRole('button', {name: 'Add key'}).click();
  await page.keyboard.press('e');
  await expect(next.locator('.sc-keybinding-warning').first()).toContainText('also bound to “Zoom in”');
  await expect(row('zoom.in').locator('.sc-keybinding-warning')).toContainText('also bound to “Next frame”');
  await page.screenshot({path: testInfo.outputPath('settings.png')});
  await next.getByRole('button', {name: 'Remove E'}).click();
  await expect(row('zoom.in').locator('.sc-keybinding-warning')).toHaveCount(0);

  // Esc cancels recording.
  await next.getByRole('button', {name: 'Add key'}).click();
  await page.keyboard.press('Escape');
  await expect(next.getByRole('button', {name: 'Add key'})).toBeVisible();

  // The binding is stored in user settings, as an override only.
  const settings = await (await request.get('/api/settings/user')).json();
  expect(settings.keybindings).toEqual({'frame.next': ['KeyD', 'ArrowRight', 'KeyP']});

  // Label: P steps a frame; the help overlay lists the new key.
  await page.goto(`/label/${groupId}?frame=30`);
  const s0 = page.locator('.sc-view-surface').first();
  await expect(s0).toHaveAttribute('data-frame-index', '30');
  await page.keyboard.press('p');
  await expect(page).toHaveURL(/frame=31/);
  await page.keyboard.press('h');
  const help = page.getByRole('complementary', {name: 'Keyboard shortcuts'});
  await expect(help).toBeVisible();
  await expect(help.locator('.sc-help-row').filter({has: page.getByText('Next frame', {exact: true})}).locator('kbd')).toHaveText(['D', '→', 'P']);
  await page.screenshot({path: testInfo.outputPath('help.png')});
  await page.keyboard.press('Escape');
  await expect(help).toBeHidden();

  // g / f jump to the next / previous labeled moment.
  await page.keyboard.press('g');
  await expect(page).toHaveURL(/frame=40/);
  await page.keyboard.press('f');
  await expect(page).toHaveURL(/frame=20/);
  await page.keyboard.press('f');
  await expect(page).toHaveURL(/frame=20/); // nothing earlier

  // Tab moves the active view.
  const views = page.locator('.sc-view');
  await page.locator('.sc-views').click({position: {x: 2, y: 2}});
  const before = await views.evaluateAll((els) => els.findIndex((e) => e.classList.contains('is-active')));
  await page.keyboard.press('Tab');
  await expect(views.nth((before + 1) % 3)).toHaveClass(/is-active/);
  await page.keyboard.press('Shift+Tab');
  await expect(views.nth(before)).toHaveClass(/is-active/);

  // b flags the moment (the rail shows the active view's status) and unflags it.
  const slider = page.locator('.sc-slider');
  const sliderBox = await slider.boundingBox();
  await page.keyboard.press('Tab'); // cam_1 has the label at frame 20
  await expect(page.locator('.sc-rail .sc-status-chip')).toHaveText('In progress');
  await page.keyboard.press('b');
  await expect(page.locator('.sc-status-chip')).toHaveText('Flagged');
  expect(await slider.boundingBox()).toEqual(sliderBox); // status changes never move the scrub bar
  const flagged = await (await request.get(`/api/labels/frames?group_id=${groupId}&status=flagged`)).json();
  expect(flagged.map((f: {frame_index: number}) => f.frame_index)).toEqual([20, 20, 20]);
  await page.keyboard.press('b');
  await expect(page.locator('.sc-status-chip')).toHaveText('In progress');

  // Reset all: P no longer steps.
  await page.goto('/settings#shortcuts');
  await page.getByRole('button', {name: 'Reset all'}).click();
  await expect(row('frame.next').locator('kbd')).toHaveText(['D', '→']);
  await page.goto(`/label/${groupId}?frame=30`);
  await expect(page.locator('.sc-view-surface').first()).toHaveAttribute('data-frame-index', '30');
  await page.keyboard.press('p');
  await page.keyboard.press('d');
  await expect(page).toHaveURL(/frame=31$/);
});
