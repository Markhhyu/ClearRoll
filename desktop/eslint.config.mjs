import js from '@eslint/js';
import tseslint from 'typescript-eslint';
import reactHooks from 'eslint-plugin-react-hooks';
import sonarjs from 'eslint-plugin-sonarjs';
import globals from 'globals';

export default tseslint.config(
  { ignores: ['dist/**', 'agent-dist/**', 'release/**', 'node_modules/**', 'src-tauri/**', 'public/**', 'test-results/**', 'playwright-report/**'] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.{ts,tsx}'],
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
    plugins: { 'react-hooks': reactHooks, sonarjs },
    rules: {
      ...reactHooks.configs.recommended.rules,
      // The app does not use React Compiler; keep classic hook rules strict
      // while disabling v7 compiler-only heuristics that reject intentional
      // state resets and manual memoization dependencies.
      'react-hooks/set-state-in-effect': 'off',
      'react-hooks/preserve-manual-memoization': 'off',
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
      '@typescript-eslint/consistent-type-imports': 'error',
      // Industry-standard bug & duplication guards (eslint-plugin-sonarjs):
      'sonarjs/no-all-duplicated-branches': 'error',
      'sonarjs/no-identical-conditions': 'error',
      'sonarjs/no-identical-expressions': 'error',
      'sonarjs/no-element-overwrite': 'error',
      'sonarjs/no-collection-size-mischeck': 'error',
      'sonarjs/no-use-of-empty-return-value': 'error',
      'sonarjs/no-extra-arguments': 'error',
      'no-unreachable-loop': 'error',
      'sonarjs/no-identical-functions': ['error', 5],
    },
  },
  {
    files: ['scripts/**/*.mjs', '*.mjs'],
    languageOptions: { globals: { ...globals.node } },
  },
);
