import { Channel, invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { getCurrentWebview } from '@tauri-apps/api/webview';
import { getCurrentWindow } from '@tauri-apps/api/window';
import { ask, message, open, save } from '@tauri-apps/plugin-dialog';
import { error as logError, info as logInfo, warn as logWarn } from '@tauri-apps/plugin-log';
import { openUrl, revealItemInDir } from '@tauri-apps/plugin-opener';
import type { AppPaths, DisplayProfile, FileEntry, Platform, TestBridgeConfig, TestBridgeLogs } from './index';
import { matchesImportFormat, PHOTO_PICKER_EXTENSIONS } from '@shared/fileTypes';

/** Tauri's IPC carries JSON; base64 keeps a multi-megabyte PNG reasonable. */
function base64(bytes: Uint8Array): string {
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

export function tauriPlatform(): Platform {
  return {
    kind: 'tauri',
    diagnosticsGet: () => invoke<unknown>('diagnostics_get'),
    diagnosticsSet: (settings) => invoke<unknown>('diagnostics_set', { settings }),
    diagnosticsSaveBundle: (path, summary, includePaths) => invoke<string>('diagnostics_save_bundle', { path, summary, includePaths }),
    diagnosticsClearLogs: () => invoke<number>('diagnostics_clear_logs'),
    agentAccessGet: () => invoke<unknown>('agent_access_get'),
    agentAccessSet: (enabled) => invoke<unknown>('agent_access_set', { enabled }),
    agentCliInstall: () => invoke<string>('agent_cli_install'),
    agentCliUninstall: () => invoke<void>('agent_cli_uninstall'),
    listImages: (dir) => invoke<FileEntry[]>('list_images', { dir }),
    expandPaths: (paths) => invoke<FileEntry[]>('expand_paths', { paths }),
    renameImage: (from, to) => invoke<void>('rename_image', { from, to }),
    // A host without the preview command must fail closed. An extra flag
    // on sidecar_load would be silently ignored by an older desktop.
    sidecarLoad: (image) => invoke<unknown | null>('sidecar_preview', { image }),
    sidecarSnapshot: (image, intent) => invoke(intent === 'edit' ? 'sidecar_load' : 'sidecar_preview', { image, snapshot: true }),
    sidecarSave: (image, sidecar) => invoke<{ path: string; token: unknown }>('sidecar_save', { image, sidecar, receipt: true }),
    portraitSwap: (image, expected, next, access) => invoke<string>('portrait_swap', { image, expected, next, access }),
    sidecarPath: (image) => invoke<string>('sidecar_path', { image }),
    workspaceBegin: () => invoke<number>('workspace_begin'),
    workspaceEnd: (token) => invoke<void>('workspace_end', { token }),
    agentChanges: () => invoke<{ revision: string; paths: string[]; all?: boolean } | null>('agent_changes'),
    pairCreate: (folder, value) => invoke<FileEntry>('pair_create', { folder, value }),
    pairLoad: (path) => invoke<unknown | null>('pair_load', { path }),
    pairSave: (path, value, receipt) => invoke<{ token: unknown }>('pair_save', { path, value, receipt }),
    pairList: (folder) => invoke<FileEntry[]>('pair_list', { folder }),
    pairDelete: (path) => invoke<void>('pair_delete', { path }),
    storeRead: (area, name) => invoke<unknown | null>('store_read', { area, name }),
    storeWrite: (area, name, value) => invoke<void>('store_write', { area, name, value }),
    catalogThumbSave: (image, data) => invoke<string>('catalog_thumb_save', { image, data: Array.from(data) }),
    catalogThumbRead: (image) => invoke<string | null>('catalog_thumb_read', { image }),
    catalogThumbRemove: (image) => invoke<void>('catalog_thumb_remove', { image }),
    takeLaunchPaths: () => invoke<string[]>('take_launch_paths'),
    pathExists: (path) => invoke<boolean>('path_exists', { path }),
    ensureDir: (path) => invoke<void>('ensure_dir', { path }),
    appPaths: () => invoke<AppPaths>('app_paths'),
    displayProfile: () => invoke<DisplayProfile>('display_profile'),
    onDisplayChange(callback) {
      let active = true;
      const window = getCurrentWindow();
      const listeners: (() => void)[] = [];
      const refresh = () => { if (active) callback(); };
      for (const subscription of [window.onMoved(refresh), window.onScaleChanged(refresh)]) {
        void subscription.then((off) => {
          if (active) listeners.push(off);
          else off();
        }).catch(() => { /* Browser media, focus and resize events still apply. */ });
      }
      return () => {
        active = false;
        for (const off of listeners) off();
      };
    },
    closeWindow: () => getCurrentWindow().close(),
    testBridgeConfig: () => invoke<TestBridgeConfig>('test_bridge_config'),
    testBridgeReadLogs: (maxLines = 200) => invoke<TestBridgeLogs>('test_bridge_read_logs', { maxLines }),
    async pickFolder(title) {
      const r = await open({ directory: true, multiple: false, title });
      return typeof r === 'string' ? r : null;
    },
    async pickFiles(title, format = 'all') {
      const r = await open({
        multiple: true,
        title,
        filters: [
          {
            name: format === 'all' ? 'Photographs' : format.toUpperCase(),
            extensions: PHOTO_PICKER_EXTENSIONS.filter((ext) => matchesImportFormat('.' + ext, format)),
          },
          { name: 'All files', extensions: ['*'] },
        ],
      });
      if (Array.isArray(r)) return r;
      return typeof r === 'string' ? [r] : [];
    },
    async pickPackArchive(title) {
      const path = await open({ multiple: false, title, filters: [{ name: 'ZIP', extensions: ['zip', 'ZIP'] }] });
      return typeof path === 'string' ? path : null;
    },
    writePlan: (path, text) => invoke<void>('save_plan_markdown', { path, text }),
    async pickXmp(title) {
      const path = await open({ multiple: false, title, filters: [{ name: 'XMP', extensions: ['xmp', 'XMP'] }] });
      return typeof path === 'string' ? invoke<string>('catalog_xmp_read', { path }) : null;
    },
    readXmp: (path) => invoke<string>('catalog_xmp_read', { path }),
    writeXmp: (path, text) => invoke<void>('catalog_xmp_write', { path, text }),
    async pickSave(title, defaultPath, ext) {
      const r = await save({ title, defaultPath, filters: [{ name: ext.toUpperCase(), extensions: [ext] }] });
      return r ?? null;
    },
    saveImage: (path, data) => invoke<void>('save_image', { path, data: base64(data) }),
    reveal: (path) => revealItemInDir(path),
    openUrl: (url) => openUrl(url),
    downloadUpdate(version, cachedOnly, onProgress) {
      const progress = new Channel<number>();
      progress.onmessage = onProgress;
      return invoke<boolean>('download_update', { version, cachedOnly, progress });
    },
    installUpdate: version => invoke<void>('install_update', { version }),
    async message(title, text, kind = 'info') {
      await message(text, { title, kind });
    },
    confirm: (title, text, kind = 'warning') => ask(text, { title, kind }),
    onOpenPaths(cb) {
      const un = listen<string[]>('open-paths', (e) => cb(e.payload));
      return () => void un.then((f) => f());
    },
    onDrop(cb) {
      const un = getCurrentWebview().onDragDropEvent((e) => {
        if (e.payload.type === 'drop') cb(e.payload.paths);
      });
      return () => void un.then((f) => f());
    },
    setTitle: (title) => getCurrentWindow().setTitle(title),
    log(level, msg) {
      void (level === 'error' ? logError(msg) : level === 'warn' ? logWarn(msg) : logInfo(msg)).catch(() => {});
    },
    async toggleFullscreen() {
      const w = getCurrentWindow();
      await w.setFullscreen(!(await w.isFullscreen()));
    },
  };
}
