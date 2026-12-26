/** M2: the Datasets tab. Take a snapshot with a live preview, see its counts, export it for
 * DeepLabCut and review the exported images with the labels read back from the files, drawn
 * where they were labeled (pixel centers at integers, README §4). */
import {expect, test} from '@playwright/test';
import {setUp} from './project';

test('M2: snapshot, export, review', async ({page, request}, testInfo) => {
  const {keypointIds, videoIds} = await setUp(request, 'M2 datasets');
  const observations = [];
  for (let frame = 0; frame < 40; frame += 4) {
    for (const video_id of videoIds) {
      observations.push(
        {video_id, frame_index: frame, keypoint_id: keypointIds.nose!, x: 30, y: 20},
        {video_id, frame_index: frame, keypoint_id: keypointIds.left_ear!, x: 60.25, y: 45.5},
        {video_id, frame_index: frame, keypoint_id: keypointIds.tail_base!, x: 90, y: 70},
      );
    }
  }
  // Frame 40: in progress (nose only): left out unless "in progress" is chosen.
  observations.push({video_id: videoIds[0]!, frame_index: 40, keypoint_id: keypointIds.nose!, x: 10, y: 10});
  expect((await request.put('/api/labels/observations', {data: {observations}})).ok()).toBeTruthy();

  await page.goto('/datasets');
  await expect(page.getByText('No snapshots yet.')).toBeVisible();
  await page.getByRole('button', {name: 'New snapshot…'}).first().click();
  const dialog = page.getByRole('dialog', {name: 'New snapshot'});
  await expect(dialog.locator('.sc-split-preview')).toContainText('30 images: 24 train, 6 test');
  await dialog.getByLabel('in progress').check();
  await expect(dialog.locator('.sc-split-preview')).toContainText('31 images');
  await dialog.getByLabel('in progress').uncheck();
  await dialog.getByRole('spinbutton', {name: 'Test fraction'}).fill('0.3');
  await dialog.getByRole('spinbutton', {name: 'Test fraction'}).press('Enter'); // ValueSelector commits on Enter or blur
  await expect(dialog.locator('.sc-split-preview')).toContainText('30 images: 21 train, 9 test');
  await dialog.getByRole('textbox', {name: 'Snapshot name'}).fill('first');
  await dialog.getByRole('button', {name: 'Create snapshot'}).click();
  await expect(dialog).toBeHidden();

  await expect(page).toHaveURL(/\/datasets\/m2_datasets_dataset_1$/);
  await expect(page.getByRole('heading', {name: 'first'})).toBeVisible();
  const counts = page.locator('.sc-card .sc-table').first();
  await expect(counts.getByRole('row', {name: /^Images/})).toContainText('21');
  await expect(counts.getByRole('row', {name: /^Images/})).toContainText('9');

  await page.getByRole('button', {name: 'Export', exact: true}).click();
  await expect(page.getByText('Exported images')).toBeVisible({timeout: 60_000});
  const items = page.locator('.sc-review-item');
  await expect(items).toHaveCount(30);
  await page.getByRole('group', {name: 'Show'}).getByRole('button', {name: 'Test'}).click();
  await expect(items).toHaveCount(9);
  // The points sit where they were labeled: SVG pixel i spans [i, i+1), so x 60.25 → 60.75.
  const circles = items.first().locator('svg circle');
  await expect(circles).toHaveCount(6);
  await expect(circles.nth(2)).toHaveAttribute('cx', '60.75');
  await expect(circles.nth(2)).toHaveAttribute('cy', '46');
  await page.screenshot({path: testInfo.outputPath('datasets.png'), fullPage: true});
  await items.first().click();
  const large = page.getByRole('dialog').filter({has: page.locator('.sc-review-large')});
  await expect(large).toContainText('left_ear: 60.3, 45.5');
  await page.screenshot({path: testInfo.outputPath('review-large.png')});
});
