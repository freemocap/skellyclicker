import {configureStore, createSlice, type PayloadAction} from '@reduxjs/toolkit';
import {useDispatch, useSelector} from 'react-redux';
import {api} from '../api/api';
import {labelingReducer} from '../features/labeling/state';

export type ConnectionStateName = 'DISCONNECTED' | 'CONNECTING' | 'CONNECTED' | 'RECONNECTING' | 'FAILED';

interface LiveState {
  connection: ConnectionStateName;
}

const live = createSlice({
  name: 'live',
  initialState: {connection: 'DISCONNECTED'} as LiveState,
  reducers: {
    connectionChanged(state, action: PayloadAction<ConnectionStateName>) {
      state.connection = action.payload;
    },
  },
});

export const {connectionChanged} = live.actions;

export const store = configureStore({
  reducer: {[api.reducerPath]: api.reducer, live: live.reducer, labeling: labelingReducer},
  middleware: (getDefault) => getDefault().concat(api.middleware),
});

export type RootState = ReturnType<typeof store.getState>;
export type AppDispatch = typeof store.dispatch;
export const useAppDispatch = useDispatch.withTypes<AppDispatch>();
export const useAppSelector = useSelector.withTypes<RootState>();
