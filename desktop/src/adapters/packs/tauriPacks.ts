// tauriPacks.ts — the PackPort adapter over the Rust installer.

import { Channel, invoke } from '@tauri-apps/api/core';
import { inTauri } from '../../host/transport';
import type { PackBorder, PackInstallCancel, PackInstallOptions, PackInstallProgress, PackInstallResult, PackPort, PackPreset, RepositoryPack, InstalledPack } from '../../ports/packs';

function trackedArguments(options: PackInstallOptions) {
  const progress = new Channel<PackInstallProgress>();
  progress.onmessage = options.onProgress;
  return { operationId: options.operationId, progress };
}

export function createTauriPackPort(): PackPort {
  return {
    async install(path, options) {
      if (!inTauri()) throw new Error('content packs require the desktop app');
      return options
        ? invoke<PackInstallResult>('pack_install_tracked', { path, ...trackedArguments(options) })
        : invoke<PackInstallResult>('pack_install', { path });
    },
    async cancelInstall(operationId) {
      if (!inTauri()) return 'not_found';
      return invoke<PackInstallCancel>('pack_cancel_install', { operationId });
    },
    async list() {
      if (!inTauri()) return { root: '', packs: [] as InstalledPack[] };
      return invoke<{ root: string; packs: InstalledPack[] }>('pack_list');
    },
    async uninstall(id, version) {
      if (!inTauri()) throw new Error('content packs require the desktop app');
      await invoke('pack_uninstall', version === undefined ? { id } : { id, version });
    },
    async uninstallImpact(id, version) {
      if (!inTauri()) return [];
      return invoke<string[]>('pack_uninstall_impact', version === undefined ? { id } : { id, version });
    },
    async setActive(id, version) {
      if (!inTauri()) throw new Error('content packs require the desktop app');
      await invoke('pack_set_active', { id, version });
    },
    async setIgnored(id, version, ignored) {
      if (!inTauri()) throw new Error('content packs require the desktop app');
      await invoke('pack_set_ignored', { id, version, ignored });
    },
    async repositoryList() {
      if (!inTauri()) return { configured: false, packs: [] };
      return invoke<{ configured: boolean; packs: RepositoryPack[] }>('pack_repository_list');
    },
    async repositoryInstall(id, version, options) {
      if (!inTauri()) throw new Error('content packs require the desktop app');
      return options
        ? invoke<PackInstallResult>('pack_repository_install_tracked', { id, version, ...trackedArguments(options) })
        : invoke<PackInstallResult>('pack_repository_install', { id, version });
    },
    async profileRoots(refs) {
      if (!inTauri()) return [];
      return invoke<string[]>('pack_profile_roots', { refs });
    },
    async presets() {
      if (!inTauri()) return [];
      return invoke<PackPreset[]>('pack_presets');
    },
    async watermarks() {
      if (!inTauri()) return [];
      return invoke<PackPreset[]>('pack_watermarks');
    },
    async borders() {
      if (!inTauri()) return [];
      return invoke<PackBorder[]>('pack_borders');
    },
  };
}