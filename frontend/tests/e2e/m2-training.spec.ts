/** M2: train from the UI with the fake backend. Install its environment, train a first model
 * on a new snapshot (live run page: progress, charts, our evaluation), train again in the same
 * model (a new shuffle), and cancel a run. */
import {expect, test, type APIRequestContext, type Page} from '@playwright/test';
import {setUp} from './project';

async function labelFrames(request: APIRequestContext, keypointIds: Record<string, string>, videoIds: string[]): Promise<void> {
  const observations = [];
  for (let frame = 0; frame < 60; frame += 5) {
    for (const [v, video_id] of videoIds.entries()) {
      for (const [k, keypoint_id] of Object.values(keypointIds).entries()) {
        observations.push({video_id, frame_index: frame, keypoint_id, x: 40 + 10 * k + v, y: 50 + frame / 5});
      }
    }
  }
  expect((await request.put('/api/labels/observations', {data: {observations}})).ok()).toBeTruthy();
}

/** Start training from the open Train dialog, accepting pre-flight warnings if there are any. */
async function startTraining(page: Page): Promise<void> {
  const dialog = page.getByRole('dialog', {name: 'Train a model'});
  await dialog.getByRole('button', {name: 'Start training'}).click();
  const anyway = dialog.getByRole('button', {name: 'Start anyway'});
  await expect(anyway.or(page.getByRole('link', {name: '← Runs'}))).toBeVisible();
  if (await anyway.isVisible()) await anyway.click();
  await expect(dialog).toBeHidden();
}

test('M2: install the env, train, train again, cancel', async ({page, request}, testInfo) => {
  const {keypointIds, videoIds} = await setUp(request, 'M2 training');
  await labelFrames(request, keypointIds, videoIds);
  // Specs share one home: start without the fake env, to install it from the UI.
  await request.delete('/api/backends/fake/env');

  await page.goto('/models');
  await expect(page.getByRole('tab', {name: 'Models'})).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByText('No models yet.')).toBeVisible();

  // The fake backend's environment: install it from its status line.
  const envLine = page.locator('.sc-env-line', {hasText: 'Fake backend'});
  await expect(envLine).toContainText('not installed');
  await envLine.getByRole('button', {name: 'Install'}).click();
  const envDialog = page.getByRole('dialog', {name: 'Fake backend (tests) environment'});
  await envDialog.getByRole('button', {name: 'Install'}).click();
  await expect(envDialog.locator('dd.sc-env-ready')).toBeVisible({timeout: 120_000});
  await envDialog.getByRole('button', {name: /^Close/}).click();
  await expect(envLine).toContainText('ready');

  // First model: a new one, on a new snapshot of the current labels.
  await page.getByRole('button', {name: 'Train a model…'}).click();
  const dialog = page.getByRole('dialog', {name: 'Train a model'});
  await expect(dialog.getByRole('combobox', {name: 'Model', exact: true})).toHaveValue('+new');
  await dialog.getByRole('combobox', {name: 'Backend', exact: true}).selectOption('fake');
  await dialog.getByRole('textbox', {name: 'Name', exact: true}).fill('Mice');
  await expect(dialog.getByRole('combobox', {name: 'Labels', exact: true})).toHaveValue('+new');
  await expect(dialog.locator('.sc-split-preview')).toContainText('36 images');
  await dialog.getByRole('spinbutton', {name: 'Epochs', exact: true}).fill('5');
  await page.screenshot({path: testInfo.outputPath('train-dialog.png')});
  await startTraining(page);

  await expect(page).toHaveURL(/\/models\/mice\/m2_training_fake_1$/);
  await expect(page.locator('.sc-page-header .sc-run-succeeded')).toHaveText('Finished', {timeout: 60_000});
  const charts = page.locator('.sc-charts').first();
  await expect(charts.getByText('Train loss')).toBeVisible();
  await expect(charts.getByText('Test RMSE')).toBeVisible();
  const evaluation = page.getByRole('region', {name: 'Evaluation of the final checkpoint'});
  await expect(evaluation.getByRole('columnheader', {name: 'Test'})).toBeVisible();
  await expect(evaluation.getByRole('row', {name: /^RMSE px/})).toContainText('1.00');
  await expect(page.getByText('mice, iteration 0, shuffle 1')).toBeVisible();
  await page.screenshot({path: testInfo.outputPath('run.png'), fullPage: true});

  // Again, in the same model: the default. Same snapshot → iteration 0, shuffle 2.
  await page.getByRole('link', {name: '← Runs'}).click();
  await expect(page.getByRole('heading', {name: 'Mice'})).toBeVisible();
  await page.getByRole('button', {name: 'Train…'}).last().click();
  await expect(dialog.getByRole('combobox', {name: 'Model', exact: true})).toHaveValue('mice');
  await expect(dialog.getByRole('combobox', {name: 'Labels', exact: true})).toHaveValue('m2_training_dataset_1');
  await dialog.getByRole('spinbutton', {name: 'Epochs', exact: true}).fill('400');
  await startTraining(page);
  await expect(page.getByText('mice, iteration 0, shuffle 2')).toBeVisible();
  await expect(page.locator('.sdk-run-activity')).toBeVisible();
  await expect(page.locator('.sc-charts').first().getByText('Train loss')).toBeVisible();
  await page.getByRole('button', {name: 'Cancel'}).click();
  await expect(page.locator('.sc-page-header .sc-run-cancelled')).toHaveText('Cancelled', {timeout: 30_000});

  await page.getByRole('link', {name: '← Runs'}).click();
  const rows = page.locator('.sc-table tbody tr');
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText('Cancelled');
  await expect(rows.nth(1)).toContainText('Finished');
  await expect(page.locator('.sc-model-item', {hasText: 'Mice'})).toContainText('2 runs');
  await page.screenshot({path: testInfo.outputPath('model.png'), fullPage: true});
});
