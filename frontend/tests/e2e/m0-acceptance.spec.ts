/** README M0 acceptance: open a project, register a group of 3 videos, scrub to frame N in
 * the browser, and see that the frame's burned-in barcode reads N in every view. */
import {expect, test, type Locator, type Page} from '@playwright/test';
import {readFileSync} from 'node:fs';
import {basename, dirname, join} from 'node:path';
import {brightPixel, readBarcodeWith} from './barcode';
import {FIXTURE_JSON} from './global-setup';
import {lumaAt, shoot, transformOf} from './view';

const fixtures = JSON.parse(readFileSync(FIXTURE_JSON, 'utf8')) as {frames: number; paths: string[]};

/** Barcode of every view, decoded from the pixels actually on screen. */
async function shownBarcodes(page: Page): Promise<number[]> {
  const surfaces = page.locator('.sc-view-surface');
  await expect(surfaces).toHaveCount(fixtures.paths.length);
  const values: number[] = [];
  for (const surface of await surfaces.all()) {
    const shot = await shoot(page, surface);
    try {
      values.push(readBarcodeWith((x, y) => lumaAt(shot, x, y)));
    } catch {
      values.push(-1); // nothing readable drawn yet; expect.poll retries
    }
  }
  return values;
}

/** The submit button in `scope` is disabled and hovering it shows `reason`. */
async function expectDisabledReason(page: Page, scope: Locator, reason: string): Promise<void> {
  const wrapper = scope.locator('.sc-submit .button-sm-group');
  await expect(wrapper.locator('button')).toBeDisabled();
  await wrapper.hover();
  await expect(page.locator('.tooltip-container', {hasText: reason})).toBeVisible();
  await page.mouse.move(0, 0);
}

/** The views fit the workspace: no scrolling, every image box inside the visible area. */
async function expectViewsFit(page: Page): Promise<void> {
  // (The view boxes are the surfaces.)
  await expect
    .poll(() =>
      page.evaluate(() => {
        const main = document.querySelector('.sc-main')!;
        const area = main.getBoundingClientRect();
        const boxes = [...document.querySelectorAll('.sc-view-surface')].map((e) => e.getBoundingClientRect());
        return (
          main.scrollHeight <= main.clientHeight &&
          main.scrollWidth <= main.clientWidth &&
          boxes.length > 0 &&
          boxes.every((b) => b.width > 50 && b.top >= area.top && b.bottom <= area.bottom + 0.5 && b.right <= area.right + 0.5)
        );
      }),
    )
    .toBe(true);
}

/** A locator's box once it has stopped changing (views relayout a frame or two after a resize). */
async function settledBox(locator: Locator): Promise<{x: number; y: number; width: number; height: number}> {
  let last = '';
  await expect
    .poll(async () => {
      const now = JSON.stringify(await locator.boundingBox());
      const same = now === last;
      last = now;
      return same;
    }, {intervals: [100]})
    .toBe(true);
  return JSON.parse(last);
}

async function expectFrame(page: Page, n: number): Promise<void> {
  await expect(page.getByRole('spinbutton')).toHaveValue(String(n));
  await expect.poll(() => shownBarcodes(page), {timeout: 10_000}).toEqual(fixtures.paths.map(() => n));
}

test('M0: scrub a 3-view group and every view shows the requested frame', async ({page}, testInfo) => {
  const home = process.env.SC_E2E_HOME!;
  await page.goto('/');

  // First launch asks who is labeling (pre-filled with the OS login name).
  const author = page.getByRole('dialog', {name: "Who's labeling?"});
  await expect(author).toBeVisible();
  await expect(author.getByRole('textbox', {name: 'Your name'})).not.toHaveValue('');
  await author.getByRole('textbox', {name: 'Your name'}).fill('E2E Tester');
  await author.getByRole('button', {name: 'Save'}).click();
  await expect(author).toBeHidden();
  await expect(page.getByRole('button', {name: 'Labeling as E2E Tester'})).toBeVisible();

  // Create a project. The button says why it's disabled until the form is complete.
  const create = page.locator('form', {has: page.getByRole('heading', {name: 'New Project'})});
  const createButton = create.getByRole('button', {name: 'Create project'});
  await expect(createButton).toBeDisabled();
  await expectDisabledReason(page, create, 'Enter a name for the project');
  await create.getByRole('textbox', {name: 'Name', exact: true}).fill('E2E study');
  await expectDisabledReason(page, create, 'Choose where to create the project');

  // Pick the location with the folder picker.
  await create.getByRole('button', {name: 'Browse…'}).click();
  const picker = page.getByRole('dialog', {name: 'Choose Where to Create the Project'});
  await picker.getByLabel('Folder path').fill(home);
  await picker.getByLabel('Folder path').press('Enter');
  await expect(picker.getByLabel('Folder path')).toHaveValue(home);
  await picker.getByRole('button', {name: 'Choose this folder'}).click();
  await expect(picker).toBeHidden();
  await expect(create.getByRole('textbox', {name: 'Location'})).toHaveValue(home);
  await expect(create).toContainText(`Creates ${join(home, 'E2E_study')}`);

  await create.getByRole('textbox', {name: 'Keypoints'}).fill('nose, tail_base');
  await createButton.click();
  await expect(page.locator('.sc-project-name')).toHaveText('E2E study');

  // Register a synchronized group of 3 videos, chosen with the video picker.
  await page.getByRole('button', {name: 'Add recording…'}).click();
  const form = page.locator('form', {has: page.getByRole('heading', {name: 'Add Recording'})});
  await expectDisabledReason(page, form, 'Add at least one video');
  await form.getByRole('button', {name: 'Choose videos…'}).click();
  const videoPicker = page.getByRole('dialog', {name: 'Choose Videos'});
  await videoPicker.getByLabel('Folder path').fill(dirname(fixtures.paths[0]!));
  await videoPicker.getByLabel('Folder path').press('Enter');
  await expectDisabledReason(page, videoPicker, 'Select at least one video');
  await videoPicker.getByText('Select all 3 videos here').click();
  await page.screenshot({path: testInfo.outputPath('picker.png')});
  await videoPicker.getByRole('button', {name: 'Add 3 videos'}).click();
  await expect(videoPicker).toBeHidden();
  await expect(form.getByRole('textbox', {name: 'Video files'})).toHaveValue([...fixtures.paths].sort().join('\n'));

  // The name defaults to the recording folder; clearing it disables the button, with a reason.
  await expect(form.getByRole('textbox', {name: 'Name', exact: true})).toHaveValue(basename(dirname(fixtures.paths[0]!)));
  await form.getByRole('textbox', {name: 'Name', exact: true}).fill('');
  await expectDisabledReason(page, form, 'Enter a name for the group');
  await form.locator('.sc-submit .button-sm-group').hover();
  await page.screenshot({path: testInfo.outputPath('disabled.png')});
  await form.getByRole('textbox', {name: 'Name', exact: true}).fill('session 1');
  await form.getByRole('combobox', {name: 'Kind'}).selectOption('synchronized');
  await form.getByRole('button', {name: 'Add recording'}).click();
  await expect(page.locator('.sc-status-ready')).toHaveCount(3, {timeout: 30_000});
  // Backend logs (job states via the SDK LogHub) reach the log panel.
  await expect(page.locator('.sdk-bottom-log-panel')).toContainText(/index \w+ succeeded/);
  await page.screenshot({path: testInfo.outputPath('project.png')});

  // Scrub.
  await page.getByRole('button', {name: 'Label', exact: true}).click();
  await expect(page).toHaveURL(/\/label\//);
  const n = 97;
  await page.getByRole('spinbutton').fill(String(n));
  await expectFrame(page, n);
  await expectViewsFit(page);
  await page.setViewportSize({width: 1100, height: 1000});
  await expectViewsFit(page);
  await page.setViewportSize({width: 1400, height: 900});
  await expectViewsFit(page);

  // Zoom in on frame n's bright pixel (wheel and `e` zoom around the cursor). The cursor
  // readout and the pixels on screen must agree with where that pixel really is.
  await page.locator('.sc-views').click({position: {x: 2, y: 2}}); // focus off the frame box
  const surface = page.locator('.sc-view-surface').first();
  const box = await settledBox(surface);
  const bright = brightPixel(n, 640, 480);
  const screenOf = async (p: {x: number; y: number}) => {
    const t = await transformOf(surface);
    return {x: box.x + (p.x + 0.5) * t.s + t.tx, y: box.y + (p.y + 0.5) * t.s + t.ty};
  };
  const fitted = await transformOf(surface);
  let at = await screenOf(bright);
  await page.mouse.move(at.x, at.y);
  for (let i = 0; i < 12; i++) await page.mouse.wheel(0, -100);
  for (let i = 0; i < 20; i++) await page.keyboard.press('e');
  await expect.poll(async () => (await transformOf(surface)).s).toBeGreaterThan(10);
  at = await screenOf(bright);
  await page.mouse.move(at.x, at.y);
  const readout = page.locator('.sc-readout').first();
  await expect.poll(async () => Math.abs(Number(await readout.getAttribute('data-x')) - bright.x)).toBeLessThan(0.05);
  expect(Math.abs(Number(await readout.getAttribute('data-y')) - bright.y)).toBeLessThan(0.05);
  const zoomed = await shoot(page, surface);
  expect(lumaAt(zoomed, bright.x, bright.y)).toBeGreaterThan(100);
  expect(lumaAt(zoomed, bright.x + 3, bright.y)).toBeLessThan(60);
  await page.screenshot({path: testInfo.outputPath('zoomed.png')});

  // Pan, then reset to the fitted view.
  const beforePan = await transformOf(surface);
  await page.keyboard.press('j');
  await expect.poll(async () => (await transformOf(surface)).tx).toBeCloseTo(beforePan.tx + 0.1 * box.width, 1);
  await page.keyboard.press('r');
  await expect.poll(async () => (await transformOf(surface)).s).toBeCloseTo(fitted.s, 6);

  // Display adjustments are flagged on every view and reset with 5.
  await page.keyboard.press('2');
  await expect(page.locator('.sc-view-badges', {hasText: 'Adjusted display'})).toHaveCount(3);
  await page.keyboard.press('5');
  await expect(page.locator('.sc-view-badges', {hasText: 'Adjusted display'})).toHaveCount(0);

  // Shortcuts are ignored while typing in the frame box; move focus to the views.
  await page.locator('.sc-views').click();
  await page.keyboard.press('d');
  await expectFrame(page, n + 1);
  await page.keyboard.press('Shift+A');
  await expectFrame(page, n - 9);
  await page.getByRole('spinbutton').fill(String(fixtures.frames - 1));
  await expectFrame(page, fixtures.frames - 1);

  // The frame lives in the URL: a reload comes back to it.
  await page.reload();
  await expectFrame(page, fixtures.frames - 1);
  await page.screenshot({path: testInfo.outputPath('label.png')});

  // Switching tabs and back keeps the group and frame.
  const tabs = page.getByRole('tablist', {name: 'Workspaces'});
  await page.getByRole('spinbutton').fill('42');
  await expectFrame(page, 42);
  await tabs.getByRole('tab', {name: 'Settings'}).click();
  await expect(page).toHaveURL(/\/settings$/);
  await tabs.getByRole('tab', {name: 'Label'}).click();
  await expectFrame(page, 42);

  // After a restart (fresh page, no history), Label resumes from remembered user state.
  await page.goto('/project');
  await tabs.getByRole('tab', {name: 'Label'}).click();
  await expect(page).toHaveURL(/\/label\/[^?]+\?frame=42$/);
  await expectFrame(page, 42);

  // Closing the project clears the header and returns to the project screen.
  await page.getByRole('button', {name: 'Close project'}).click();
  await expect(page.locator('.sc-project-name')).toHaveText('No project open');
  await expect(page).toHaveURL(/\/project$/);
  await expect(page.getByRole('heading', {name: 'Open Project'})).toBeVisible();
  await expect(page.getByRole('button', {name: 'Close project'})).toHaveCount(0);
});
