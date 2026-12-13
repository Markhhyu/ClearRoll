// tauriFrameCache.ts - the FrameCachePort adapter over the Tauri commands.

import { invoke } from '@tauri-apps/api/core';
import { inTauri } from '../../host/transport';
import type { FrameCachePort } from '../../ports/frameCache';

export function createTauriFrameCachePort(): FrameCachePort {
  return {
    available: () => inTauri(),
    key: (descriptor) => invoke<string>('frame_cache_key', { descriptor }),
    probeCamera: (descriptors) => invoke<boolean[] | null>('frame_cache_probe_camera', { descriptors }),
    read: (key) => invoke<ArrayBuffer>('frame_cache_read', { key }),
    write: (frame) => invoke<boolean>('frame_cache_write', frame),
    writeFromTransport: (frameId, key, category, metadata) =>
      invoke<boolean>('frame_cache_write_ref', { frameId, key, category, metadata }),
    status: () => invoke<unknown>('frame_cache_status'),
    configure: (capBytes) => invoke<void>('frame_cache_configure', { capBytes }),
    setDirectory: (folder) => invoke<void>('frame_cache_set_directory', { folder }),
    clear: () => invoke<void>('frame_cache_clear'),
  };
}
