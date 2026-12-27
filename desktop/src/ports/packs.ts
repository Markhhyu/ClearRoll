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
  readonly modelTask?: string | null;
  readonly modelBackend?: string | null;
  readonly active?: string | null;
  readonly installed?: readonly { readonly version: string; readonly source?: { readonly kind?: string } }[];
  readonly ignoredVersions?: readonly string[];
  readonly disabled?: boolean;
  readonly blocked?: boolean;
  readonly outOfRange?: boolean;
  readonly activationError?: string | null;
}

export const LUT_ENCODINGS = ['srgb', 'display-p3', 'prophoto', 'linear', 'cineon', 'log3'] as const;
type LutEncoding = typeof LUT_ENCODINGS[number];
type LutDomain = readonly [number, number, number];

export interface PackLut {
  readonly id: string;
  readonly version: string;
  readonly title: string;
  readonly size: 17 | 33 | 65;
  readonly input: LutEncoding;
  readonly output: LutEncoding;
  readonly domainMin: LutDomain;
  readonly domainMax: LutDomain;
  /** Interleaved RGB in CUBE file order, red index changing fastest. */
  readonly rgb: Float32Array;
}

export interface PackBorder {
  readonly active?: boolean;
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

export interface RepositoryPack {
  readonly id: string;
  readonly version: string;
  readonly name: string;
  readonly kind: string;
  readonly app: string;
  readonly license: string;
  readonly provenance: string;
  readonly author: string;
  readonly size?: number;
  readonly publishedAt?: string;
}

export type PackInstallStage = 'reading' | 'fetching_index' | 'downloading' | 'verifying' | 'staging' | 'committing';
export interface PackInstallProgress {
  readonly stage: PackInstallStage;
  readonly completed?: number;
  readonly total?: number;
  readonly cancellable: boolean;
}
export interface PackInstallOptions {
  readonly operationId: string;
  readonly onProgress: (progress: PackInstallProgress) => void;
}
export type PackInstallCancel = 'accepted' | 'too_late' | 'not_found';
export const PACK_INSTALL_CANCELLED = 'pack_install_cancelled';

export interface PackPort {
  /** No caller-provided paths. The desktop verifies both model weights against its pins. */
  portrait?(part: 'active' | 'detector' | 'landmarker'): Promise<ArrayBuffer>;
  install(path: string, options?: PackInstallOptions): Promise<PackInstallResult>;
  cancelInstall?(operationId: string): Promise<PackInstallCancel>;
  list(): Promise<{ root: string; packs: InstalledPack[] }>;
  uninstall(id: string, version?: string): Promise<void>;
  /** Active dependent packs that this uninstall would newly block. */
  uninstallImpact?(id: string, version?: string): Promise<string[]>;
  setActive(id: string, version: string | null): Promise<void>;
  setIgnored(id: string, version: string, ignored: boolean): Promise<void>;
  repositoryList(): Promise<{ configured: boolean; packs: RepositoryPack[] }>;
  repositoryInstall(id: string, version: string, options?: PackInstallOptions): Promise<PackInstallResult>;
  /** The `files` directories for these exact pack versions, if on disk. */
  profileRoots(refs: readonly { id: string; version: string }[],
    required?: { stock: string; stage: 'filming' | 'printing' }): Promise<string[]>;
  /** Resolve a retained, signed LUT by exact pin. Never fall back to another version. */
  lut(ref: { id: string; version: string }): Promise<PackLut>;
  /** Edit and export presets from the active versions of installed packs. */
  presets(): Promise<PackPreset[]>;
  watermarks(): Promise<PackPreset[]>;
  /** Active picker options and retained styles used by exact frame pins. */
  borders(): Promise<PackBorder[]>;
}

const disabled: PackPort = {
  install: async () => { throw new Error('content packs require the desktop app'); },
  list: async () => ({ root: '', packs: [] }),
  uninstall: async () => { throw new Error('content packs require the desktop app'); },
  setActive: async () => { throw new Error('content packs require the desktop app'); },
  setIgnored: async () => { throw new Error('content packs require the desktop app'); },
  repositoryList: async () => ({ configured: false, packs: [] }),
  repositoryInstall: async () => { throw new Error('content packs require the desktop app'); },
  profileRoots: async () => [],
  lut: async () => { throw new Error('content packs require the desktop app'); },
  presets: async () => [],
  watermarks: async () => [],
  borders: async () => [],
};

let installed: PackPort | null = null;

export function installPackPort(port: PackPort): void {
  installed = port;
}

export function packPort(): PackPort {
  return installed ?? disabled;
}
