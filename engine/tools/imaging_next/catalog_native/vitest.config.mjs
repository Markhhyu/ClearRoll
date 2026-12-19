import { resolve } from 'node:path';

const desktop = resolve(import.meta.dirname, '../../../../desktop');
export default {
  root: import.meta.dirname,
  resolve: { alias: {
    '@shared': resolve(desktop, 'src/shared'),
    '@tauri-apps/api/core': resolve(desktop, 'node_modules/@tauri-apps/api/core.js'),
  } },
  test: { globals: true, include: ['caller.test.mjs'], environment: 'node' },
};
