// frameCache.ts - the port for the on-disk display cache.
//
// The cache policy lives in `state/displayCache.ts`; what lives behind this
// port is storage only: key derivation, framed bytes, status and clearing.
// Keeping it a port removes `@tauri-apps/api/core` from the state layer, which
// is what `state-uses-host` was warning about.

export interface FrameCachePort {
  /** False in a browser/mock run: memory only, no disk. */
  available(): boolean;
  key(descriptor: unknown): Promise<string | null>;
  /** Check embedded-preview headers without transferring pixels. Null means caching is off. */
  probeCamera(descriptors: unknown[]): Promise<boolean[] | null>;
  /** The framed header+payload bytes the state layer decodes. */
  read(key: string): Promise<ArrayBuffer>;
  /** One framed image; true when it was stored. */
  write(frame: Uint8Array): Promise<boolean>;
  /** Store an already-transferred large frame directly from Rust's transport store. */
  writeFromTransport?(frameId: number, key: string, category: 'camera' | 'print', metadata: Record<string, unknown>): Promise<boolean>;
  status(): Promise<unknown>;
  configure(capBytes: number): Promise<void>;
  setDirectory(folder: string | null): Promise<void>;
  clear(): Promise<void>;
}

let installed: FrameCachePort | null = null;

/** Before the composition root runs (and in unit tests) the cache is memory-only. */
const disabled: FrameCachePort = {
  available: () => false,
  key: async () => null,
  probeCamera: async () => null,
  read: async () => { throw new Error('frame cache is not installed'); },
  write: async () => false,
  status: async () => null,
  configure: async () => {},
  setDirectory: async () => {},
  clear: async () => {},
};

export function installFrameCachePort(port: FrameCachePort): void {
  installed = port;
}

export function frameCache(): FrameCachePort {
  return installed ?? disabled;
}
