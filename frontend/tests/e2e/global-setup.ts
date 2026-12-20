import {execFileSync} from 'node:child_process';
import {mkdirSync, writeFileSync} from 'node:fs';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, '../../..');
export const FIXTURE_DIR = join(repo, 'backend/tests/fixtures/.cache/e2e');
export const FIXTURE_JSON = join(FIXTURE_DIR, 'fixtures.json');

export default function globalSetup(): void {
  mkdirSync(FIXTURE_DIR, {recursive: true});
  const out = execFileSync('uv', ['run', 'python', join(here, 'make_fixtures.py'), FIXTURE_DIR], {cwd: repo, encoding: 'utf8'});
  writeFileSync(FIXTURE_JSON, out.trim().split('\n').pop()!);
}
