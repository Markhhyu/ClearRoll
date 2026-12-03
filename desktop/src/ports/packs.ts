// packs.ts — the L1 content-pack installer port.
//
// The format is desktop/docs/PACKS.md; the Rust side validates the zip,
// hashes every file and commits the local index. This port is what the Packs
// settings page calls, and a disabled implementation keeps the browser build
// honest instead of pretending a pack was installed.

export interface PackStock {
  readonly id: string;
  readonly name?: string | null;
  readonly stage?: string | null;
  readonly use?: string | null;
  readonly type?: string | null;
  readonly targetPrint?: string | null;
  readonly monochrome?: boolean;
}

export interface InstalledPack {
  readonly id: string;
  readonly version: string;
  readonly name: string | null;
  readonly kind: string | null;
  readonly license: string | null;
  readonly provenance: string | null;
  readonly description: string | null;
  readonly path: string;
  readonly stocks?: PackStock[];
}

export interface PackBorder {
  readonly pack: { id: string; version: string; name?: string | null };
  readonly style: unknown;
}

export interface PackPreset {
  readonly pack: { id: string; version: string; name?: string | null };
  readonly payload: unknown;
}

export interface PackInstallResult {
  readonly id: string;
  readonly version: string;
  readonly kind: string;
  readonly name: string;
}

export interface PackPort {
  install(path: string): Promise<PackInstallResult>;
  list(): Promise<{ root: string; packs: InstalledPack[] }>;
  uninstall(id: string): Promise<void>;
  /** The `files` directories for these exact pack versions, if on disk. */
  profileRoots(refs: readonly { id: string; version: string }[]): Promise<string[]>;
  /** Edit presets from every installed preset pack's active version. */
  presets(): Promise<PackPreset[]>;
  /** Border styles from every installed border pack's active version. */
  borders(): Promise<PackBorder[]>;
}

const disabled: PackPort = {
  install: async () => { throw new Error('content packs require the desktop app'); },
  list: async () => ({ root: '', packs: [] }),
  uninstall: async () => { throw new Error('content packs require the desktop app'); },
  profileRoots: async () => [],
  presets: async () => [],
  borders: async () => [],
};

let installed: PackPort | null = null;

export function installPackPort(port: PackPort): void {
  installed = port;
}

export function packPort(): PackPort {
  return installed ?? disabled;
}