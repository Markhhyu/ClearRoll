// platform — everything the app asks of the operating system, behind one
// interface: Tauri commands and plugins in the app, an in-memory stand-in in
// the browser (layout harness, plain `vite`).

import type { ImportFormat } from '@shared/fileTypes';
import { inTauri } from '../host/transport';
import { browserPlatform } from './browser';
import { tauriPlatform } from './tauri';

export interface FileEntry {
  path: string;
  name: string;
  size: number;
  mtime_ms: number;
}

export interface AppPaths {
  appData: string;
  sidecars: string;
  logs: string;
  home: string;
  pictures: string;
  os: string;
  version: string;
}

export interface TestBridgeConfig {
  enabled: boolean;
  dataDir: string | null;
}

export interface TestBridgeLogs {
  file: string | null;
  directory: string;
  lineCount: number;
  lines: string[];
}

export interface DisplayProfile {
  monitor: string | null;
  profile: { status: 'compositor' | 'missing' | 'invalid' } | { status: 'icc'; sha256: string };
}

export interface Platform {
  readonly kind: 'tauri' | 'browser';
  listImages(dir: string): Promise<FileEntry[]>;
  expandPaths(paths: string[]): Promise<FileEntry[]>;
  /** Rename a photograph on disk. The caller migrates the catalog and thumbs. */
  renameImage(from: string, to: string): Promise<void>;
  /** Plain reads never migrate records or grant write receipts. */
  sidecarLoad(image: string): Promise<unknown | null>;
  /** A preview has only a comparison stamp. Editing also needs a write receipt. */
  sidecarSnapshot?(image: string, intent: 'preview' | 'edit'): Promise<{ raw: unknown; token: { stamp: string } }>;
  sidecarSave(image: string, sidecar: unknown): Promise<string | { path: string; token: unknown }>;
  portraitSwap?(image: string, expected: string, next: unknown, access?: string): Promise<string>;
  sidecarPath(image: string): Promise<string>;
  workspaceBegin(): Promise<number>;
  workspaceEnd(token: number): Promise<void>;
  agentChanges(): Promise<{ revision: string; paths: string[]; all?: boolean } | null>;
  pairCreate(folder: string, value: unknown): Promise<FileEntry>;
  pairLoad(path: string): Promise<unknown | null>;
  pairSave(path: string, value: unknown, receipt?: unknown): Promise<void | { token: unknown }>;
  pairList(folder: string): Promise<FileEntry[]>;
  pairDelete(path: string): Promise<void>;
  storeRead(area: string, name: string): Promise<unknown | null>;
  storeWrite(area: string, name: string, value: unknown): Promise<void>;
  /** Cache a library preview JPEG (base64-encoded read-back). */
  catalogThumbSave(image: string, data: Uint8Array): Promise<string>;
  catalogThumbRead(image: string): Promise<string | null>;
  catalogThumbRemove(image: string): Promise<void>;
  takeLaunchPaths(): Promise<string[]>;
  pathExists(path: string): Promise<boolean>;
  ensureDir(path: string): Promise<void>;
  appPaths(): Promise<AppPaths>;
  displayProfile?(): Promise<DisplayProfile>;
  onDisplayChange?(callback: () => void): () => void;
  testBridgeConfig(): Promise<TestBridgeConfig>;
  testBridgeReadLogs(maxLines?: number): Promise<TestBridgeLogs>;
  pickFolder(title: string): Promise<string | null>;
  pickFiles(title: string, format?: ImportFormat): Promise<string[]>;
  pickPackArchive(title: string): Promise<string | null>;
  writePlan(path: string, text: string): Promise<void>;
  pickXmp(title: string): Promise<string | null>;
  readXmp(path: string): Promise<string>;
  writeXmp(path: string, text: string): Promise<void>;
  pickSave(title: string, defaultPath: string, ext: string): Promise<string | null>;
  /** Write encoded image bytes to a path returned by pickSave. */
  saveImage(path: string, data: Uint8Array): Promise<void>;
  reveal(path: string): Promise<void>;
  openUrl(url: string): Promise<void>;
  downloadUpdate(version: string, cachedOnly: boolean, progress: (percent: number) => void): Promise<boolean>;
  installUpdate(version: string): Promise<void>;
  message(title: string, text: string, kind?: 'info' | 'warning' | 'error'): Promise<void>;
  confirm(title: string, text: string, kind?: 'info' | 'warning'): Promise<boolean>;
  onOpenPaths(cb: (paths: string[]) => void): () => void;
  onDrop(cb: (paths: string[]) => void): () => void;
  setTitle(title: string): Promise<void>;
  closeWindow(): Promise<void>;
  log(level: 'info' | 'warn' | 'error', message: string): void;
  toggleFullscreen(): Promise<void>;
  /** Diagnostics settings and the support bundle (Settings › Diagnostics). */
  diagnosticsGet(): Promise<unknown>;
  diagnosticsSet(settings: unknown): Promise<unknown>;
  diagnosticsSaveBundle(path: string, summary: unknown, includePaths: boolean): Promise<string>;
  diagnosticsClearLogs(): Promise<number>;
  /** The local command-line/agent switch (Settings › Agents). */
  agentAccessGet(): Promise<unknown>;
  agentAccessSet(enabled: boolean): Promise<unknown>;
  agentCliInstall(): Promise<string>;
  agentCliUninstall(): Promise<void>;
}

let instance: Platform | null = null;
export function platform(): Platform {
  if (!instance) instance = inTauri() ? tauriPlatform() : browserPlatform();
  return instance;
}

/** The path's last component, whichever separator the OS uses. */
export const baseName = (p: string) => p.split(/[\\/]/).pop() ?? p;
export const dirName = (p: string) => {
  const i = Math.max(p.lastIndexOf('/'), p.lastIndexOf('\\'));
  return i > 0 ? p.slice(0, i) : p;
};
export const joinPath = (dir: string, name: string) => {
  const sep = dir.includes('\\') && !dir.includes('/') ? '\\' : '/';
  return dir.endsWith(sep) ? dir + name : dir + sep + name;
};
