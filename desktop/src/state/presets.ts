// presets.ts (state) — saved looks: one JSON store entry, applied like an edit.
//
// A preset holds the film parameters and the adjustment layers of the photograph
// it was saved from. Saving reads the open photograph; applying writes those two
// groups through the normal setters, so undo, sidecar saving, and the print
// request all run exactly as they do for a manual edit.

import { createStore } from 'zustand/vanilla';
import { useStore } from 'zustand';
import {
  type Preset,
  type PresetsFile,
  BUILTIN_FILM_PRESETS,
  PRESETS_SCHEMA_VERSION,
  PRESETS_STORE_AREA,
  PRESETS_STORE_NAME,
  createPreset,
  decodePresets,
  encodePresets,
  patchFromPreset,
  presetProcessVersion,
  type PresetPatch,
} from '@shared/presets';
import { LINEAR_PROCESS_VERSION } from '@shared/sidecar';
import { decodeFilmParams } from '@shared/params';
import { decodeAdjustments } from '@shared/adjustments';
import { platform } from '../platform';
import { packPort, type PackPreset } from '../ports/packs';
import { selectFilmLook, sessionStore, setAdjustments, setParams, setPresetPackRef } from './session';

interface PresetsState {
  presets: Preset[];
  ready: boolean;
  error: string | null;
}

const INITIAL: PresetsState = { presets: [], ready: false, error: null };

const store = createStore<PresetsState>(() => INITIAL);
const get = store.getState;

export const presetsStore = store;
export const usePresets = <T,>(sel: (s: PresetsState) => T): T => useStore(store, sel);

const set = store.setState;
let saveQueue: Promise<void> = Promise.resolve();

function persist(): Promise<void> {
  // Pack presets live in their archives; only user presets are saved here.
  const presets = get().presets.filter((preset) => !preset.pack);
  saveQueue = saveQueue
    .then(() => platform().storeWrite(PRESETS_STORE_AREA, PRESETS_STORE_NAME, encodePresets({ schemaVersion: PRESETS_SCHEMA_VERSION, presets })))
    .catch((e: unknown) => set({ error: `Could not save presets: ${String(e)}` }));
  return saveQueue;
}

function packPresets(entries: readonly PackPreset[]): Preset[] {
  const out: Preset[] = [];
  for (const [index, entry] of entries.entries()) {
    const payload = entry.payload as Record<string, unknown> | null;
    if (!payload || typeof payload !== 'object' || payload.kind !== 'edit') continue;
    if (!payload.params || typeof payload.params !== 'object') continue;
    out.push({
      id: `pack:${entry.pack.id}@${entry.pack.version}:${index}`,
      name: typeof payload.name === 'string' && payload.name.trim() ? payload.name.trim() : entry.pack.name ?? entry.pack.id,
      createdAt: 0,
      processVersion: presetProcessVersion(payload.processVersion),
      params: decodeFilmParams(payload.params),
      adjustments: decodeAdjustments(payload.adjustments),
      pack: { id: entry.pack.id, version: entry.pack.version },
    });
  }
  return out;
}

/** Load the saved presets and the installed preset packs once at startup. */
export async function bootPresets(): Promise<void> {
  try {
    const [raw, packed] = await Promise.all([
      platform().storeRead(PRESETS_STORE_AREA, PRESETS_STORE_NAME).catch(() => null),
      packPort().presets().catch(() => [] as PackPreset[]),
    ]);
    const file: PresetsFile = decodePresets(raw);
    set({ presets: [...packPresets(packed), ...file.presets], ready: true });
  } catch (e) {
    set({ ready: true, error: `Could not load presets: ${String(e)}` });
  }
}

/** Reload just the pack catalogue; never race a pending user-preset save. */
export async function refreshPackPresets(): Promise<void> {
  const entries = await packPort().presets();
  set({ presets: [...packPresets(entries), ...get().presets.filter((preset) => !preset.pack)] });
}

/** Save the open photograph's settings as a new preset and return its id. */
export async function saveCurrentPreset(name: string): Promise<string | null> {
  const sidecar = sessionStore.getState().sidecar;
  if (!sidecar) {
    set({ error: 'Open a photograph before saving a preset.' });
    return null;
  }
  const preset = createPreset(name, sidecar);
  set({ presets: [preset, ...get().presets], error: null });
  await persist();
  return preset.id;
}

function applyPatch(patch: PresetPatch, sourceVersion?: number): boolean {
  const { sidecar, pair, pairLayer } = sessionStore.getState();
  // Older presets have no version. Keep their original full-grade behaviour
  // on PV2. Other processes and individual half-frame layers cannot use LUTs.
  const includeLook = sidecar.processVersion === LINEAR_PROCESS_VERSION &&
    (!pair || pairLayer === 'film') &&
    (sourceVersion === undefined || sourceVersion === LINEAR_PROCESS_VERSION);
  if (!setParams(() => patch.params, 'preset')) return false;
  setAdjustments((current) => includeLook ? patch.adjustments : { ...patch.adjustments, lookLut: current.lookLut });
  return true;
}

/** Apply a preset to the open photograph (undoable, saved in its sidecar). */
export function applyPreset(id: string): boolean {
  if (sessionStore.getState().batchExporting) return false;
  const preset = get().presets.find((p) => p.id === id);
  if (!preset) return false;
  if (!sessionStore.getState().sidecar) {
    set({ error: 'Open a photograph before applying a preset.' });
    return false;
  }
  if (!applyPatch(patchFromPreset(preset), preset.processVersion)) return false;
  if (preset.pack) setPresetPackRef(preset.pack);
  return true;
}

/** Apply one of the curated built-in film looks (undoable, saved in its sidecar). */
export function applyBuiltinPreset(id: string): boolean {
  if (sessionStore.getState().batchExporting) return false;
  const preset = BUILTIN_FILM_PRESETS.find((p) => p.id === id);
  if (!preset) return false;
  if (!sessionStore.getState().sidecar) {
    set({ error: 'Open a photograph before applying a preset.' });
    return false;
  }
  return selectFilmLook(preset);
}

export async function deletePreset(id: string): Promise<void> {
  if (get().presets.find((p) => p.id === id)?.pack) return;
  set({ presets: get().presets.filter((p) => p.id !== id), error: null });
  await persist();
}

export async function renamePreset(id: string, name: string): Promise<void> {
  if (get().presets.find((p) => p.id === id)?.pack) return;
  const trimmed = name.trim();
  if (!trimmed) return;
  set({ presets: get().presets.map((p) => (p.id === id ? { ...p, name: trimmed } : p)), error: null });
  await persist();
}

export function clearPresetError(): void {
  set({ error: null });
}
