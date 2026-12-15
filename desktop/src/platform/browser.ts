// The browser stand-in: a fixed mock roll and localStorage for sidecars.

import type { AppPaths, FileEntry, Platform } from './index';
import { matchesImportFormat } from '@shared/fileTypes';
import { decodePair } from '@shared/pair';

const ROLL = '/mock/Roll 01';
const NAMES = ['DSC_0001.NEF', 'DSC_0002.NEF', 'DSC_0003.NEF', 'DSC_0004.ARW', 'DSC_0005.ARW', 'IMG_0006.CR3', 'scan_0007.tif', 'scan_0008.jpg'];

function entries(dir: string): FileEntry[] {
  return NAMES.map((name, i) => ({ path: `${dir}/${name}`, name, size: 24_000_000 + i, mtime_ms: 1.79e12 + i * 1000 }));
}

function ls(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

export function browserPlatform(): Platform {
  const catalogThumbs = new Map<string, string>();
  const dropListeners = new Set<(p: string[]) => void>();
  const openListeners = new Set<(p: string[]) => void>();
  const pairEntry = (path: string): FileEntry => ({ path, name: path.split('/').pop()!, size: ls()?.getItem(`pair:${path}`)?.length ?? 0, mtime_ms: Date.now() });
  const pairPaths = (): string[] => { try { const paths: unknown = JSON.parse(ls()?.getItem('pair:index') ?? '[]'); return Array.isArray(paths) ? paths.filter((p): p is string => typeof p === 'string') : []; } catch { return []; } };
  const pairRead = (path: string) => { try { const raw = ls()?.getItem(`pair:${path}`); return raw ? JSON.parse(raw) as unknown : null; } catch { return null; } };
  const pairWrite = (path: string, value: unknown) => {
    if (!path.startsWith('/mock/.pairs/') || !decodePair(value)) throw new Error('Invalid pair recipe or store path');
    ls()?.setItem(`pair:${path}`, JSON.stringify(value));
  };
  (window as unknown as Record<string, unknown>).__spkOpenPaths = (paths: string[]) => openListeners.forEach((l) => l(paths));
  return {
    kind: 'browser',
    diagnosticsGet: async () => { throw new Error('Diagnostics require the desktop app'); },
    diagnosticsSet: async () => { throw new Error('Diagnostics require the desktop app'); },
    diagnosticsSaveBundle: async () => { throw new Error('Diagnostics require the desktop app'); },
    diagnosticsClearLogs: async () => 0,
    agentAccessGet: async () => { throw new Error('Local tool access requires the desktop app'); },
    agentAccessSet: async () => { throw new Error('Local tool access requires the desktop app'); },
    agentCliInstall: async () => { throw new Error('Local tool access requires the desktop app'); },
    agentCliUninstall: async () => {},
    listImages: async (dir) => entries(dir),
    expandPaths: async (paths) =>
      paths.flatMap((p) => (/\.[a-z0-9]+$/i.test(p) ? [{ path: p, name: p.split('/').pop()!, size: 1, mtime_ms: 0 }] : entries(p))),
    async renameImage(from, to) {
      // The browser mock roll is fixed; renaming only has to be observable.
      if (!from || !to) throw new Error('renameImage needs two paths');
      if (from === to) return;
    },
    async sidecarLoad(image) {
      const v = ls()?.getItem('sidecar:' + image);
      return v ? JSON.parse(v) : null;
    },
    async sidecarSave(image, sidecar) {
      ls()?.setItem('sidecar:' + image, JSON.stringify(sidecar));
      return 'localStorage:sidecar:' + image;
    },
    sidecarPath: async (image) => 'localStorage:sidecar:' + image,
    workspaceBegin: async () => 0,
    workspaceEnd: async () => {},
    agentChanges: async () => null,
    async pairCreate(folder, value) {
      if (decodePair(value)?.folder !== folder) throw new Error('Pair folder mismatch');
      const path = `/mock/.pairs/Half-Frame Pair ${crypto.randomUUID()}.spektrapair`;
      pairWrite(path, value); ls()?.setItem('pair:index', JSON.stringify([...pairPaths(), path]));
      return pairEntry(path);
    },
    pairLoad: async (path) => pairRead(path),
    pairSave: async (path, value) => { pairWrite(path, value); },
    pairList: async (folder) => pairPaths().filter((path) => decodePair(pairRead(path))?.folder === folder).map(pairEntry),
    async pairDelete(path) {
      if (!path.startsWith('/mock/.pairs/')) throw new Error('Only stored pair recipes may be removed');
      ls()?.removeItem(`pair:${path}`); ls()?.removeItem(`sidecar:${path}`);
      ls()?.setItem('pair:index', JSON.stringify(pairPaths().filter((p) => p !== path)));
    },
    async storeRead(area, name) {
      const v = ls()?.getItem(`store:${area}/${name}`);
      return v ? JSON.parse(v) : null;
    },
    async storeWrite(area, name, value) {
      ls()?.setItem(`store:${area}/${name}`, JSON.stringify(value));
    },
    async catalogThumbSave(image, data) {
      let binary = '';
      for (const byte of data) binary += String.fromCharCode(byte);
      catalogThumbs.set(image, btoa(binary));
      return image;
    },
    async catalogThumbRead(image) {
      return catalogThumbs.get(image) ?? null;
    },
    async catalogThumbRemove(image) {
      catalogThumbs.delete(image);
    },
    takeLaunchPaths: async () => {
      const q = new URLSearchParams(location.search).get('open');
      return q === null ? [] : [q || ROLL];
    },
    pathExists: async () => false,
    ensureDir: async () => {},
    appPaths: async (): Promise<AppPaths> => ({
      appData: '(browser)',
      sidecars: '(localStorage)',
      logs: '(console)',
      home: '/mock',
      pictures: '/mock',
      os: 'browser',
      version: '1.10.0',
    }),
    testBridgeConfig: async () => ({
      enabled: new URLSearchParams(location.search).get('testBridge') === '1',
      dataDir: null,
    }),
    testBridgeReadLogs: async () => ({
      file: null,
      directory: '(browser)',
      lineCount: 0,
      lines: [],
    }),
    pickFolder: async () => ROLL,
    pickFiles: async (_title, format = 'all') => entries(ROLL).filter((e) => matchesImportFormat(e.path, format)).slice(0, 3).map((e) => e.path),
    pickPackArchive: async () => null,
    pickXmp: () => new Promise<string | null>((resolve, reject) => {
      const input = document.createElement('input');
      input.type = 'file';
      input.accept = '.xmp';
      input.addEventListener('cancel', () => resolve(null), { once: true });
      input.addEventListener('change', () => {
        const file = input.files?.[0];
        if (!file) resolve(null);
        else if (file.size > 1024 * 1024) reject(new Error('XMP exceeds 1 MiB'));
        else void file.text().then(resolve, reject);
      }, { once: true });
      input.click();
    }),
    readXmp: async () => { throw new Error('Use the file picker in the browser'); },
    async writePlan(path, text) {
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' }));
      link.download = path;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    },
    async writeXmp(path, text) {
      const url = URL.createObjectURL(new Blob([text], { type: 'application/rdf+xml' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = path.split(/[\\/]/).pop() || 'photo.xmp';
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    },
    pickSave: async (_t, defaultPath) => defaultPath,
    async saveImage(path, data) {
      const type = /\.jpe?g$/i.test(path) ? 'image/jpeg' : 'image/png';
      const blob = new Blob([data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength) as ArrayBuffer], { type });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = path.split(/[\\/]/).pop() || 'instant-collage.png';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    },
    reveal: async (p) => console.info('reveal', p),
    openUrl: async (u) => void window.open(u, '_blank'),
    downloadUpdate: async () => false,
    installUpdate: async () => { throw new Error('Windows only'); },
    message: async (title, text) => window.alert(`${title}\n\n${text}`),
    confirm: async (title, text) => window.confirm(`${title}\n\n${text}`),
    onOpenPaths(cb) {
      openListeners.add(cb);
      return () => openListeners.delete(cb);
    },
    onDrop(cb) {
      dropListeners.add(cb);
      return () => dropListeners.delete(cb);
    },
    setTitle: async (t) => void (document.title = t),
    closeWindow: async () => window.close(),
    log: (level, m) => console[level === 'error' ? 'error' : level === 'warn' ? 'warn' : 'info'](m),
    toggleFullscreen: async () => {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    },
  };
}
