// tauriPacks.ts — the PackPort adapter over the Rust installer.

import { Channel, invoke } from '@tauri-apps/api/core';
import { inTauri } from '../../host/transport';
import { decodeFrame } from '../../shared/framing';
import { LUT_ENCODINGS, type PackLut } from '../../ports/packs';
import type { PackBorder, PackInstallCancel, PackInstallOptions, PackInstallProgress, PackInstallResult, PackPort, PackPreset, RepositoryPack, InstalledPack } from '../../ports/packs';

function domain(value: unknown): value is PackLut['domainMin'] {
  return Array.isArray(value) && value.length === 3 && value.every(Number.isFinite);
}

function readLut(buffer: ArrayBuffer, id: string, version: string): PackLut {
  const { header, payload } = decodeFrame(new Uint8Array(buffer));
  const meta = header as Omit<PackLut, 'rgb'> | null;
  if (!meta || meta.id !== id || meta.version !== version || typeof meta.title !== 'string'
    || !LUT_ENCODINGS.includes(meta.input) || !LUT_ENCODINGS.includes(meta.output)
    || !domain(meta.domainMin) || !domain(meta.domainMax)
    || !meta.domainMin.every((lo, i) => lo < meta.domainMax[i]!)
    || ![17, 33, 65].includes(meta.size) || payload.byteLength !== 12 * meta.size ** 3) {
    throw new Error('invalid LUT frame');
  }
  // JSON headers can end at an unaligned byte offset. Both desktop targets are little-endian.
  const rgb = new Float32Array(payload.slice().buffer);
  if (!rgb.every(Number.isFinite)) throw new Error('non-finite LUT sample');
  return { ...meta, rgb };
}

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
    portrait: (part) => invoke<ArrayBuffer>('pack_portrait', { part }),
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
    async lut({ id, version }) {
      if (!inTauri()) throw new Error('content packs require the desktop app');
      return readLut(await invoke<ArrayBuffer>('pack_lut', { id, version }), id, version);
    },
    async profileRoots(refs, required) {
      if (!inTauri()) return [];
      return invoke<string[]>('pack_profile_roots', required ? { refs, required } : { refs });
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
