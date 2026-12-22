/** Labeling UI state that several components share: the active view (keyboard target),
 * display-only image adjustments (synced across views, 04 §Image adjustments), and the
 * open group's layout. Layout, overlay toggles, adjustments and (unsynchronized groups)
 * per-video frames belong to a group: `openGroup` loads them, and the workspace saves
 * them back (prefs.ts). */
import {createSlice, type PayloadAction} from '@reduxjs/toolkit';
import {nextLayout, type LayoutMode} from './layout';
import type {GroupViewPrefs} from './prefs';
import {NO_ADJUSTMENTS, type Adjustments} from './views/imageRenderer';

/** Same steps as the current app: brightness ±10/255; contrast ±0.1 below 1, ±1 from 1 to 10. */
export const BRIGHTNESS_STEP = 10 / 255;

export function stepContrast(c: number, up: boolean): number {
  const next = up ? (c < 1 ? c + 0.1 : c + 1) : c > 1 ? c - 1 : c - 0.1;
  return Math.round(Math.min(10, Math.max(0.1, next)) * 10) / 10;
}

export function stepBrightness(b: number, up: boolean): number {
  return Math.min(1, Math.max(-1, b + (up ? BRIGHTNESS_STEP : -BRIGHTNESS_STEP)));
}

interface LabelingState {
  /** The group the per-group fields below belong to (null before one is opened). */
  groupId: string | null;
  layout: LayoutMode;
  /** Unsynchronized groups: each video's own current frame. */
  frames: Record<string, number>;
  activeVideoId: string | null;
  /** One active keypoint shared by all views (04, decided). */
  activeKeypointId: string | null;
  /** After placing, move to the next keypoint (`c`; on by default, as now). */
  autoAdvance: boolean;
  /** Keypoint names next to markers (`n`) and the markers themselves (`,`). */
  showNames: boolean;
  showLabels: boolean;
  /** Epipolar guides for the active keypoint in calibrated groups (`t`, 05). */
  showEpipolar: boolean;
  adjustments: Adjustments;
}

const slice = createSlice({
  name: 'labeling',
  initialState: {
    groupId: null,
    layout: 'grid',
    frames: {},
    activeVideoId: null,
    activeKeypointId: null,
    autoAdvance: true,
    showNames: true,
    showLabels: true,
    showEpipolar: true,
    adjustments: NO_ADJUSTMENTS,
  } as LabelingState,
  reducers: {
    /** Switch to `groupId` with its remembered settings (or the defaults). */
    openGroup(state, action: PayloadAction<{groupId: string; prefs: GroupViewPrefs; defaultLayout: LayoutMode}>) {
      const {groupId, prefs, defaultLayout} = action.payload;
      state.groupId = groupId;
      state.layout = prefs.layout ?? defaultLayout;
      state.showNames = prefs.showNames ?? true;
      state.showLabels = prefs.showLabels ?? true;
      state.showEpipolar = prefs.showEpipolar ?? true;
      state.adjustments = prefs.adjustments ?? NO_ADJUSTMENTS;
      state.activeVideoId = prefs.activeVideoId ?? null;
      state.frames = prefs.frames ?? {};
    },
    setLayout(state, action: PayloadAction<LayoutMode>) {
      state.layout = action.payload;
    },
    cycleLayout(state) {
      state.layout = nextLayout(state.layout);
    },
    setVideoFrame(state, action: PayloadAction<{videoId: string; frame: number}>) {
      state.frames[action.payload.videoId] = action.payload.frame;
    },
    setActiveKeypoint(state, action: PayloadAction<string | null>) {
      state.activeKeypointId = action.payload;
    },
    toggleAutoAdvance(state) {
      state.autoAdvance = !state.autoAdvance;
    },
    toggleNames(state) {
      state.showNames = !state.showNames;
    },
    toggleLabels(state) {
      state.showLabels = !state.showLabels;
    },
    toggleEpipolar(state) {
      state.showEpipolar = !state.showEpipolar;
    },
    setActiveVideo(state, action: PayloadAction<string | null>) {
      state.activeVideoId = action.payload;
    },
    brightness(state, action: PayloadAction<boolean>) {
      state.adjustments.brightness = stepBrightness(state.adjustments.brightness, action.payload);
    },
    contrast(state, action: PayloadAction<boolean>) {
      state.adjustments.contrast = stepContrast(state.adjustments.contrast, action.payload);
    },
    resetAdjustments(state) {
      state.adjustments = NO_ADJUSTMENTS;
    },
  },
});

export const labelingActions = slice.actions;
export const labelingReducer = slice.reducer;
