/** API setup for e2e specs: a fresh project with a 3-view synchronized group, indexed. */
import {expect, type APIRequestContext} from '@playwright/test';
import {mkdtempSync, readFileSync} from 'node:fs';
import {join} from 'node:path';
import {FIXTURE_JSON} from './global-setup';

export const fixtures = JSON.parse(readFileSync(FIXTURE_JSON, 'utf8')) as {frames: number; paths: string[]};
const KEYPOINTS = ['nose', 'left_ear', 'tail_base'];

export interface Obs {
  video_id: string;
  keypoint_id: string;
  x: number | null;
  y: number | null;
  visibility: string;
}

export async function setUp(request: APIRequestContext, name: string): Promise<{groupId: string; keypointIds: Record<string, string>; videoIds: string[]}> {
  await request.put('/api/settings/user', {data: {author: 'M1 Tester'}});
  await request.patch('/api/state/user', {data: {author_asked: true}});
  const path = join(mkdtempSync(join(process.env.SC_E2E_HOME!, 'm1-')), 'project');
  const project = await request.post('/api/projects', {data: {path, name, keypoint_names: KEYPOINTS}});
  expect(project.ok()).toBeTruthy();
  const keypointIds = Object.fromEntries(
    ((await project.json()).skeleton.keypoints as {keypoint_id: string; name: string}[]).map((k) => [k.name, k.keypoint_id]),
  );
  const group = await (await request.post('/api/groups', {data: {kind: 'synchronized'}})).json();
  const groupId = group.group?.group_id ?? group.group_id;
  expect((await request.post(`/api/groups/${groupId}/videos`, {data: {paths: fixtures.paths}})).ok()).toBeTruthy();
  await expect
    .poll(async () => {
      const g = await (await request.get(`/api/groups/${groupId}`)).json();
      return g.videos.every((v: {index_status: string}) => v.index_status === 'ready') && g.videos.length;
    }, {timeout: 60_000})
    .toBe(fixtures.paths.length);
  const g = await (await request.get(`/api/groups/${groupId}`)).json();
  return {groupId, keypointIds, videoIds: g.videos.map((v: {video_id: string}) => v.video_id)};
}

/** Another group in the open project, with `paths`, indexed. Returns its id and video ids. */
export async function addGroup(request: APIRequestContext, kind: string, paths: string[]): Promise<{groupId: string; videoIds: string[]}> {
  const group = await (await request.post('/api/groups', {data: {kind}})).json();
  const groupId = group.group?.group_id ?? group.group_id;
  expect((await request.post(`/api/groups/${groupId}/videos`, {data: {paths}})).ok()).toBeTruthy();
  await expect
    .poll(async () => {
      const g = await (await request.get(`/api/groups/${groupId}`)).json();
      return g.videos.every((v: {index_status: string}) => v.index_status === 'ready') && g.videos.length;
    }, {timeout: 60_000})
    .toBe(paths.length);
  const g = await (await request.get(`/api/groups/${groupId}`)).json();
  return {groupId, videoIds: g.videos.map((v: {video_id: string}) => v.video_id)};
}

export async function saved(request: APIRequestContext, groupId: string, frame: number): Promise<Obs[]> {
  const moment = await (await request.get(`/api/labels/moment?group_id=${groupId}&frame=${frame}`)).json();
  return moment.views.flatMap((v: {observations: Obs[]}) => v.observations);
}

export function find(list: Obs[], videoId: string, keypointId: string): Obs | undefined {
  return list.find((o) => o.video_id === videoId && o.keypoint_id === keypointId);
}
