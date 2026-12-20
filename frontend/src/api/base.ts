import {createApi, fetchBaseQuery} from '@reduxjs/toolkit/query/react';
import {apiBaseUrl} from '../app/backend';

/** Empty RTK Query API; `generated.ts` (codegen from openapi.json) injects every endpoint. */
export const baseApi = createApi({
  reducerPath: 'api',
  baseQuery: fetchBaseQuery({baseUrl: apiBaseUrl()}),
  endpoints: () => ({}),
});
