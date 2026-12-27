// clipboard.ts — RFC-027's settings clipboard (`Model/SettingsClipboard.swift`):
// what Copy Settings takes and what Paste Settings writes, in groups ticked
// at copy time. Pure: Sidecar in, Sidecar out.
//
// A paste writes *settings, not solved numbers*: the target meters its own
// exposure and fits its own Scene Placement (`placementNeedsFit`).

import { LINEAR_PROCESS_VERSION, type Sidecar } from './sidecar.ts';
import { normalizeHsl } from './adjustments.ts';
import { jsonEqual } from './params.ts';
import { placementIntent } from './latitude.ts';

import { type CLIPBOARD_GROUPS, GROUP_PATHS } from './params.generated.ts';
export { CLIPBOARD_GROUPS, DEFAULT_CLIPBOARD_GROUPS, GROUP_PATHS } from './params.generated.ts';

export type ClipboardGroup = (typeof CLIPBOARD_GROUPS)[number];

export interface SettingsClip {
  groups: ClipboardGroup[];
  settings: Sidecar;
  sourceName: string;
  draft?: boolean;
}

type Obj = Record<string, unknown>;

function getPath(o: Obj, path: string): unknown {
  return path.split('.').reduce<unknown>((v, k) => (v && typeof v === 'object' ? (v as Obj)[k] : undefined), o);
}
function setPath(o: Obj, path: string, value: unknown): Obj {
  const [head, ...rest] = path.split('.');
  if (!rest.length) return { ...o, [head!]: value };
  return { ...o, [head!]: setPath(((o[head!] as Obj) ?? {}) as Obj, rest.join('.'), value) };
}

function pasteLook(out: Obj, source: Sidecar, target: Sidecar): Obj {
  // A PV1 photo cannot render a look. Don't silently arm one, or clear
  // a PV2 target's choice when pasting adjustments from a PV1 source.
  if (source.processVersion !== LINEAR_PROCESS_VERSION || target.processVersion !== LINEAR_PROCESS_VERSION) return out;
  const pin = source.adjustments.lookLut;
  // Legacy packs.lut metadata alone is not an editable look.
  if (!pin && !target.adjustments.lookLut) return out;
  const packs = { ...(out.packs as Sidecar['packs']) };
  if (pin) packs.lut = { id: pin.id, version: pin.version };
  else delete packs.lut;
  const look = pin && { id: pin.id, version: pin.version, strength: pin.strength };
  return { ...setPath(out, 'adjustments.lookLut', look), packs: Object.keys(packs).length ? packs : undefined };
}

/** The clip applied to a target sidecar. */
export function applyClip(clip: SettingsClip, target: Sidecar): Sidecar {
  let out = target as unknown as Obj;
  const src = clip.settings as unknown as Obj;
  for (const g of clip.groups) {
    for (const path of GROUP_PATHS[g]) {
      if (path === 'placementNeedsFit') continue;
      if (path === 'adjustments.lookLut') {
        out = pasteLook(out, clip.settings, target);
        continue;
      }
      const value = getPath(src, path);
      // Older presets omit the mixer. Treat that as neutral on paste too.
      out = setPath(out, path, path === 'adjustments.hsl' ? normalizeHsl(value) : structuredClone(value));
    }
    if (g === 'filmAndPaper') {
      // A partial stock paste replaces the selection, not a complete curated look.
      if (target.curatedLookId && target.curatedLookId !== clip.settings.curatedLookId)
        out = setPath(out, 'curatedLookId', undefined);
      // Stock IDs and their exact pack versions are one setting. A missing
      // source pin means built-in, not that the target's older pin wins.
      const packs = { ...(out.packs as Sidecar['packs']) };
      for (const kind of ['film', 'print'] as const) {
        const ref = clip.settings.packs?.[kind];
        if (ref) packs[kind] = structuredClone(ref); else delete packs[kind];
      }
      out = setPath(out, 'packs', Object.keys(packs).length ? packs : undefined);
    }
    if (g === 'framing') {
      const packs = { ...(out.packs as Sidecar['packs']) };
      const ref = clip.settings.packs?.border;
      if (ref) packs.border = structuredClone(ref); else delete packs.border;
      out = setPath(out, 'packs', Object.keys(packs).length ? packs : undefined);
    }
    if (g === 'scenePlacement') {
      // The pull-backs travel; the fitted curve is the source photograph's own
      // and is re-fitted on the target.
      const sl = placementIntent(clip.settings.params.sceneLatitude);
      out = setPath(out, 'params.sceneLatitude', sl);
      const active = sl.highlightPullBack > 0 || sl.shadowPullBack > 0;
      out = setPath(out, 'placementNeedsFit', active);
    }
  }
  return out as unknown as Sidecar;
}

export function clipChanges(clip: SettingsClip, target: Sidecar): boolean {
  const next = applyClip(clip, target);
  return !jsonEqual(
    {
      p: next.params,
      curatedLookId: next.curatedLookId,
      d: next.decode,
      a: next.adjustments,
      g: next.geometry,
      f: next.placementNeedsFit,
      b: next.border,
      i: next.instant,
      film: next.packs?.film,
      print: next.packs?.print,
      borderPack: next.packs?.border,
    },
    {
      p: target.params,
      curatedLookId: target.curatedLookId,
      d: target.decode,
      a: target.adjustments,
      g: target.geometry,
      f: target.placementNeedsFit,
      b: target.border,
      i: target.instant,
      film: target.packs?.film,
      print: target.packs?.print,
      borderPack: target.packs?.border,
    },
  );
}
