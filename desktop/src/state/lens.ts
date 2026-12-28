// lens.ts — the WP-3I lens group as the panel and the test bridge read it:
// which Lensfun corrections apply, the manual camera/lens pick, and the DNG
// opcode switch. Pure: it turns one `DecodeSettings` into the next one, and the
// sidecar owns the file shape (`@shared/sidecar`).
//
// Everything here is an explicit opt-in (WP-3I §2.1): a `DecodeSettings` that
// never touched these fields must stay byte-identical to HEAD, so the setters
// delete a key instead of writing a default.

import type { FileMetadata } from '@shared/protocol';
import {
  LENS_EFFECT_KEYS,
  decodeLensSelection,
  type DecodeSettings,
  type LensEffectKey,
  type LensEffects,
  type LensOpcodesMode,
  type LensSelection,
} from '@shared/sidecar';

export type EffectiveLensEffects = Record<LensEffectKey, boolean>;

/** A missing sub-switch means on: that is HEAD ("the profile has it, it is on"). */
export function effectiveLensEffects(d: Pick<DecodeSettings, 'lensEffects'>): EffectiveLensEffects {
  const out: EffectiveLensEffects = { distortion: true, tca: true, vignetting: true };
  for (const key of LENS_EFFECT_KEYS) if (d.lensEffects?.[key] === false) out[key] = false;
  return out;
}

/** Turn one correction off (an explicit `false`) or back on (the default, no key). */
export function withLensEffect(d: DecodeSettings, key: LensEffectKey, on: boolean): DecodeSettings {
  const next: LensEffects = { ...d.lensEffects };
  if (on) delete next[key];
  else next[key] = false;
  const { lensEffects: _cleared, ...rest } = d;
  return Object.keys(next).length ? { ...rest, lensEffects: next } : rest;
}

/** Apply several switches at once (the test bridge's programmatic takeover). */
export function withLensEffects(d: DecodeSettings, patch: Partial<EffectiveLensEffects>): DecodeSettings {
  let next = d;
  for (const key of LENS_EFFECT_KEYS) {
    if (patch[key] !== undefined) next = withLensEffect(next, key, patch[key]!);
  }
  return next;
}

export function lensOpcodesOf(d: Pick<DecodeSettings, 'lensOpcodes'>): LensOpcodesMode {
  return d.lensOpcodes === 'apply' ? 'apply' : 'ignore';
}

export function withLensOpcodes(d: DecodeSettings, mode: LensOpcodesMode): DecodeSettings {
  const { lensOpcodes: _cleared, ...rest } = d;
  return mode === 'apply' ? { ...rest, lensOpcodes: 'apply' } : rest;
}

/** `null` goes back to automatic EXIF matching, which writes no key. */
export function withLensSelection(d: DecodeSettings, selection: LensSelection | null): DecodeSettings {
  const { lensSelection: _cleared, ...rest } = d;
  const next = selection ? decodeLensSelection(selection) : undefined;
  return next ? { ...rest, lensSelection: next } : rest;
}

/** The sidecar's manual pick, or `undefined` for automatic matching. */
export function lensSelectionOf(d: Pick<DecodeSettings, 'lensSelection'>): LensSelection | undefined {
  return decodeLensSelection(d.lensSelection);
}

export interface LensCandidate extends LensSelection {
  /** `exif`: this file's own lens; `profile`: the profile the host matched; `recent`: picked before. */
  source: 'exif' | 'profile' | 'recent';
}

export interface CameraCandidate {
  camera: string;
  source: 'exif' | 'recent';
}

// Session memory of the picks made in this run: the Lensfun database is bundled with
// the host, not readable here, so the picker offers what the file and the user know.
// Persisting it would mean a settings migration; these are convenience rows only.
const recents: LensSelection[] = [];
const RECENT_LIMIT = 6;

export function recentLensSelections(): LensSelection[] {
  return recents.map((entry) => ({ ...entry }));
}

export function noteRecentLensSelection(selection: LensSelection | null | undefined): void {
  if (!selection?.lens) return;
  const kept = recents.filter((entry) => entry.lens !== selection.lens || entry.camera !== selection.camera);
  recents.splice(0, recents.length, { ...selection }, ...kept.slice(0, RECENT_LIMIT - 1));
}

/** Test seam: the recents module lives for the whole session, so a test resets it. */
export function resetLensRecents(): void {
  recents.splice(0, recents.length);
}

/** Manual-pick rows for the lens field: this file's EXIF lens, the matched profile, recent picks. */
export function lensCandidates(metadata: FileMetadata | null | undefined, history = recents): LensCandidate[] {
  const out: LensCandidate[] = [];
  const seen = new Set<string>();
  const add = (row: LensCandidate) => {
    // The picker keys and commits only the lens name. Keep the first row's
    // details and offer recent camera bodies in the separate camera picker.
    if (!row.lens || seen.has(row.lens)) return;
    seen.add(row.lens);
    out.push(row);
  };
  if (metadata?.lens) {
    add({
      lens: metadata.lens,
      source: 'exif',
      ...(metadata.model ? { camera: metadata.model } : {}),
      ...(typeof metadata.focal_mm === 'number' ? { focalMm: metadata.focal_mm } : {}),
      ...(typeof metadata.aperture === 'number' ? { aperture: metadata.aperture } : {}),
    });
  }
  const profile = metadata?.lens_correction?.profile;
  if (profile) add({ lens: profile, source: 'profile', ...(metadata?.model ? { camera: metadata.model } : {}) });
  for (const entry of history) add({ ...entry, source: 'recent' });
  return out;
}

/** Manual-camera rows: the EXIF model, then the cameras of recent picks. */
export function cameraCandidates(metadata: FileMetadata | null | undefined, history = recents): CameraCandidate[] {
  const out: CameraCandidate[] = [];
  const seen = new Set<string>();
  const add = (camera: string | undefined, source: CameraCandidate['source']) => {
    const name = camera?.trim();
    if (!name || seen.has(name)) return;
    seen.add(name);
    out.push({ camera: name, source });
  };
  add(metadata?.model, 'exif');
  for (const entry of history) add(entry.camera, 'recent');
  return out;
}

/** The picker's filter: a case-insensitive substring match over the names a row shows. */
export function matchesLensQuery(text: string, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return text.toLowerCase().includes(q);
}
