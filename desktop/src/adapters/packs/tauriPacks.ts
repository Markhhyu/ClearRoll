// tauriPacks.ts — the PackPort adapter over the Rust installer.

import { invoke } from '@tauri-apps/api/core';
import { inTauri } from '../../host/transport';
import type { PackBorder, PackInstallResult, PackPort, PackPreset, InstalledPack } from '../../ports/packs';

export function createTauriPackPort(): PackPort {
  return {
    async install(path: string) {
      if (!inTauri()) throw new Error('content packs require the desktop app');
      return invoke<PackInstallResult>('pack_install', { path });
    },
    async list() {
      if (!inTauri()) return { root: '', packs: [] as InstalledPack[] };
      return invoke<{ root: string; packs: InstalledPack[] }>('pack_list');
    },
    async uninstall(id: string) {
      if (!inTauri()) throw new Error('content packs require the desktop app');
      await invoke('pack_uninstall', { id });
    },
    async profileRoots(refs) {
      if (!inTauri()) return [];
      return invoke<string[]>('pack_profile_roots', { refs });
    },
    async presets() {
      if (!inTauri()) return [];
      return invoke<PackPreset[]>('pack_presets');
    },
    async borders() {
      if (!inTauri()) return [];
      return invoke<PackBorder[]>('pack_borders');
    },
  };
}