import { defineConfig } from 'vitest/config';
import desktop from '../../vitest.config.ts';

// Intentionally opt-in. A fix should not break the normal suite by removing
// an old failure that these characterization tests were written to reproduce.
export default defineConfig({
  ...desktop,
  test: {
    ...desktop.test,
    include: ['scripts/stage1/*.test.ts', 'scripts/stage1/*.test.tsx'],
    maxWorkers: 1,
    fileParallelism: false,
    pool: 'threads',
  },
});
