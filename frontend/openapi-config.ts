import type {ConfigFile} from '@rtk-query/codegen-openapi';

// `npm run api` regenerates openapi.json from the backend, then src/api/generated.ts from it.
const config: ConfigFile = {
  schemaFile: './openapi.json',
  apiFile: './src/api/base.ts',
  apiImport: 'baseApi',
  outputFile: './src/api/generated.ts',
  exportName: 'api',
  hooks: true,
  tag: true,
  // Frame images are loaded by <img> (browser cache, `?v=`), not through the store.
  filterEndpoints: (name) => name !== 'getFrame',
};

export default config;
