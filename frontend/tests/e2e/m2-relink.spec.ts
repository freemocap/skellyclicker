/** Relinking a moved video from the Project page: the group shows it missing, "Find moved
 * videos…" finds it in the folder it was moved to, and relinking brings it back. */
import {copyFileSync, mkdirSync, mkdtempSync, renameSync} from 'node:fs';
import {basename, join} from 'node:path';
import {expect, test} from '@playwright/test';
import {addGroup, fixtures, setUp} from './project';

test('M2: find a moved video and relink it', async ({page, request}) => {
  await setUp(request, 'Relink');
  const dir = mkdtempSync(join(process.env.SC_E2E_HOME!, 'relink-'));
  const name = basename(fixtures.paths[0]!);
  const old = join(dir, 'old', name);
  mkdirSync(join(dir, 'old'));
  copyFileSync(fixtures.paths[0]!, old);
  const {videoIds} = await addGroup(request, 'single', [old]);
  mkdirSync(join(dir, 'new_drive', 'day1'), {recursive: true});
  renameSync(old, join(dir, 'new_drive', 'day1', name));

  await page.goto('/project');
  await expect(page.locator('[data-missing]').first()).toBeVisible();
  await expect(page.getByText("1 video can't be found where it was.", {exact: false})).toBeVisible();
  await page.getByRole('button', {name: 'Find moved videos…'}).click();
  const dialog = page.getByRole('dialog', {name: 'Find Moved Videos'});
  await dialog.getByRole('textbox', {name: 'Look in'}).fill(join(dir, 'new_drive'));
  await dialog.getByRole('button', {name: 'Search', exact: true}).click();
  await expect(dialog.getByText('Found 1 of 1 missing video.')).toBeVisible({timeout: 30_000});
  await expect(dialog.locator(`[data-relink-video="${name}"]`)).toContainText('the same file');
  await dialog.getByRole('button', {name: 'Relink 1 video'}).click();
  await expect(dialog.getByText('Relinked 1 video.')).toBeVisible({timeout: 30_000});
  await dialog.getByRole('button', {name: 'Close', exact: true}).click();

  await expect(page.locator('[data-missing]')).toHaveCount(0);
  const video = await (await request.get(`/api/videos/${videoIds[0]}`)).json();
  expect(video.path).toContain(join('new_drive', 'day1', name));
  const frame = await request.get(`/api/videos/${videoIds[0]}/frames/3`);
  expect(frame.status()).toBe(200);
});
