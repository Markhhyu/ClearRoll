import { existsSync, readFileSync } from 'node:fs';
import { relative, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const oracleDir = import.meta.dirname;
const desktopDir = resolve(oracleDir, '../../../../../desktop');

function resolveOverlayPath() {
  if (process.env.CR65F_OVERLAY_PATH) return resolve(process.env.CR65F_OVERLAY_PATH);
  if (process.env.CR65F_MODE === 'overlay') return resolve(oracleDir, '../overlay/index.mjs');
  return null;
}

function cr65fOverlayPlugin() {
  const overlayPath = resolveOverlayPath();
  let overlayPromise = null;

  return {
    name: 'cr65f-overlay-transform',
    enforce: 'pre',
    async load(id) {
      if (!overlayPath) return null;
      const rawPath = id.split('?', 1)[0];
      if (!rawPath || rawPath.startsWith('\0')) return null;
      const cleanId = resolve(rawPath);
      const rel = relative(desktopDir, cleanId).replaceAll('\\', '/');
      if (!rel.startsWith('src/')) return null;
      if (!existsSync(cleanId)) return null;

      if (!overlayPromise) {
        if (!existsSync(overlayPath)) {
          throw new Error(`CR65F overlay module not found at ${overlayPath}`);
        }
        overlayPromise = import(pathToFileURL(overlayPath).href).then((mod) => {
          if (typeof mod.transform !== 'function') {
            throw new Error(`Overlay module ${overlayPath} must export transform(relativeFromDesktop, source)`);
          }
          return mod;
        });
      }
      const mod = await overlayPromise;
      const source = readFileSync(cleanId, 'utf8');
      const transformed = mod.transform(rel, source);
      if (typeof transformed !== 'string') {
        throw new Error(`Overlay transform(${rel}) must return a string`);
      }
      if (transformed === source) return null;
      return { code: transformed, map: null };
    },
  };
}

export default {
  root: oracleDir,
  plugins: [cr65fOverlayPlugin()],
  resolve: {
    alias: {
      '@shared': resolve(desktopDir, 'src/shared'),
      '@tauri-apps/api/core': resolve(desktopDir, 'node_modules/@tauri-apps/api/core.js'),
    },
  },
  optimizeDeps: {
    noDiscovery: true,
  },
  test: {
    globals: true,
    include: ['real_browse.test.mjs'],
    environment: 'node',
    pool: 'forks',
    maxWorkers: 1,
    fileParallelism: false,
    testTimeout: 15000,
    fsModuleCache: false,
    cache: false,
  },
};
