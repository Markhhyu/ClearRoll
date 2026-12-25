import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const desktop = resolve(dirname(fileURLToPath(import.meta.url)), '../../../../desktop');

export default {
  root: desktop,
  resolve: { alias: { '@shared': resolve(desktop, 'src/shared') } },
  test: {
    include: ['../engine/tests/imaging_next/raw02_flow/**/*.test.ts'],
    environment: 'node',
  },
};
