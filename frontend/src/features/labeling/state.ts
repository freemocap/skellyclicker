/** Labeling UI state that several components share: the active view (keyboard target) and
 * display-only image adjustments (synced across views, 04 §Image adjustments). */
import {createSlice, type PayloadAction} from '@reduxjs/toolkit';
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
  activeVideoId: string | null;
  /** One active keypoint shared by all views (04, decided). */
  activeKeypointId: string | null;
  /** After placing, move to the next keypoint (`c`; on by default, as now). */
  autoAdvance: boolean;
  /** Keypoint names next to markers (`n`) and the markers themselves (`,`). */
  showNames: boolean;
  showLabels: boolean;
  adjustments: Adjustments;
}

const slice = createSlice({
  name: 'labeling',
  initialState: {
    activeVideoId: null,
    activeKeypointId: null,
    autoAdvance: true,
    showNames: true,
    showLabels: true,
    adjustments: NO_ADJUSTMENTS,
  } as LabelingState,
  reducers: {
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
