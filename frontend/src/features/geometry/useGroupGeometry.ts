/** A group's cameras for the labeling views (05 §API): fetched once per group, then all guides
 * are computed in the browser. Only views in state `calibrated` get a camera; the rest are
 * listed with their state so the workspace can say why geometry is off there. */
import {skipToken} from '@reduxjs/toolkit/query';
import {useMemo} from 'react';
import {useGetCalibrationQuery, type CalibrationView} from '../../api/api';
import {cameraFromModel, depthRange, type Camera} from './camera-geometry';

export interface GroupGeometry {
  /** video_id → its camera at the video's size, for calibrated views only. */
  cameras: ReadonlyMap<string, Camera>;
  near: number;
  far: number;
  /** Views of an active calibration that have no usable camera. */
  off: readonly CalibrationView[];
}

export function useGroupGeometry(groupId: string, synchronized: boolean): GroupGeometry | null {
  const calibration = useGetCalibrationQuery(synchronized ? {groupId} : skipToken);
  const info = synchronized ? calibration.data : null;
  return useMemo(() => {
    if (!info || !info.active) return null;
    const cameras = new Map<string, Camera>();
    for (const view of info.views) {
      if (view.state !== 'calibrated' || !view.camera) continue;
      try {
        cameras.set(view.video_id, cameraFromModel(view.camera));
      } catch (e) {
        console.error('[geometry] unusable camera', view.camera_id, e);
      }
    }
    const {near, far} = cameras.size ? depthRange([...cameras.values()]) : {near: 1, far: 2};
    return {cameras, near, far, off: info.views.filter((v) => v.state !== 'calibrated')};
  }, [info]);
}

/** Colors for views in guides (epipolar curves): fixed by view order in the group. */
export const VIEW_COLORS = ['#4fc3f7', '#ffb74d', '#ce93d8', '#aed581', '#f48fb1', '#fff176', '#80cbc4', '#bcaaa4'];
export const viewColor = (index: number): string => VIEW_COLORS[index % VIEW_COLORS.length]!;
