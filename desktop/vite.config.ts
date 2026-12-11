import { resolve } from 'node:path';
import { defineConfig, searchForWorkspaceRoot } from 'vite';
import react from '@vitejs/plugin-react';

// The webview bundle. Tauri serves `dist/` in production and this dev server
// (port 5173, strict) in `tauri dev`; the Playwright layout harness drives the
// same server in Chromium with the browser shim standing in for the core.
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  resolve: { alias: { '@shared': resolve(import.meta.dirname, 'src/shared') } },
  optimizeDeps: { entries: ['index.html'] },
  server: {
    port: 5173,
    strictPort: true,
    host: '127.0.0.1',
    fs: { allow: [searchForWorkspaceRoot(import.meta.dirname), resolve(import.meta.dirname, '../assets/i18n')] },
    watch: {
      ignored: ['**/src-tauri/**', '**/release/**', '**/.cache/**', '**/agent-dist/**', '**/test-results/**'],
    },
  },
  envPrefix: ['VITE_', 'TAURI_ENV_'],
  build: {
    target: 'es2022',
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: false,
    chunkSizeWarningLimit: 2000,
    rolldownOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined;
          if (id.includes('/react/') || id.includes('\\react\\') || id.includes('react-dom') || id.includes('scheduler')) {
            return 'vendor-react';
          }
          if (id.includes('@radix-ui')) return 'vendor-radix';
          if (id.includes('d3-')) return 'vendor-d3';
          if (id.includes('i18next')) return 'vendor-i18n';
          return undefined;
        },
      },
    },
  },
  worker: { format: 'es' },
});
