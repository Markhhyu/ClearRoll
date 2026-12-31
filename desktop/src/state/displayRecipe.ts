// Display request sizing and cache identity are computed from one frame
// snapshot. This module does not open sessions, read pixels or schedule work.
import { canvasGeometryFor, edgeEffective, resolveFilmEdgeParams, sourceGeometryFor, stagedGateFramed } from '@shared/filmEdge';
import { frameFilmFormat, GEOMETRY_DEFAULT, outputSize } from '@shared/geometry';
import { PAIR_SIDES, pairSnapshotFor } from '@shared/pair';
import { fullDelta, type FilmParams } from '@shared/params';
import { wireRetouchOps } from '@shared/retouch';
import { legacyProcessVersions, renderProcessVersion, type DecodeSettings } from '@shared/sidecar';
import { modeOf } from '@shared/whiteBalance';
import type { DisplayCacheDescriptor } from './displayCache';
import type { SessionState } from './session';
import { effectiveNoFilm, profileRefs, shouldMapOutputGamut } from './sessionRuntime';
import { settingsStore } from './settings';

export function previewEdge() {
  return settingsStore.getState().previewLongEdge;
}

export function singleGate(s: Pick<SessionState, 'pair' | 'gate' | 'sidecar' | 'retouchActive'>) {
  return !s.pair && edgeEffective(s.sidecar.params.filmEdge, s.gate, effectiveNoFilm(s));
}

/** The first print, its host parameters and its display key share a temporary
 * gate. Saving or switching photos must never commit a half-size refit. */
export function stateForView(s: SessionState): SessionState {
  if (!s.nativeSizePending || !s.nativeSize || s.pair) return s;
  const sc = s.sidecar;
  const geometry = singleGate(s) ? stagedGateFramed(sc.geometry, sc.params.filmEdge, s.nativeSize) : sc.geometry;
  const params = geometry === sc.geometry ? { ...sc.params }
    : resolveFilmEdgeParams(sc.params, geometry, s.metadata, s.catalog, s.nativeSize);
  params.filmFormatMM = frameFilmFormat(params.filmSide, params.sideLengthMM, geometry, s.nativeSize,
    settingsStore.getState().recalculateEffectsAfterCrop);
  return { ...s, sidecar: { ...sc, params, geometry } };
}

export function previewParams(s: Pick<SessionState, 'gate' | 'catalog'>, params: FilmParams, edge = previewEdge()) {
  return { ...fullDelta(params, s.gate, s.catalog), preview_long_edge: edge };
}

export function viewFormatFor(
  s: Pick<SessionState, 'hello' | 'view'>,
  tier: 'live' | 'full',
  longEdge?: number,
  preview = previewEdge(),
): 'rgba8' | 'rgba16' {
  if (tier !== 'full' || !s.hello?.view_formats?.includes('rgba16')) return 'rgba8';
  // Keep rgba16 on Fit views; switch zoomed high-resolution detail views to rgba8 so
  // frames stay within zero-copy SHM instead of falling back to pipe copies.
  if (!s.view.fit && (longEdge === 0 || (longEdge !== undefined && longEdge > preview))) {
    return 'rgba8';
  }
  return 'rgba16';
}

/** Bound readback by the displayed detail, independently of the film tier.
 * Full-source film/grain still runs at native resolution after the idle delay.
 * 0 requests native output; nonzero is a GPU resize before CPU readback.
 */
export function viewLongEdge(s: Pick<SessionState, 'nativeSize' | 'sidecar' | 'tool' | 'view' | 'canvasPx' | 'maxTextureSize'>, preview = previewEdge()): number {
  const geometry = s.tool === 'crop' ? GEOMETRY_DEFAULT : s.sidecar.geometry;
  const out = s.nativeSize ? outputSize(geometry, s.nativeSize) : null;
  const nativeEdge = out ? Math.max(out.width, out.height) : Infinity;
  const fit = s.view.fit || s.tool === 'crop';
  const wanted = fit ? Math.max(preview, s.canvasPx.width, s.canvasPx.height)
    : Math.max(preview, Math.ceil(nativeEdge * Math.min(s.view.zoom, 1)));
  const edge = Math.max(1, Math.min(Math.ceil(wanted), s.maxTextureSize ?? 16384));
  return nativeEdge <= edge ? 0 : edge;
}

/** Only bounded fit pictures go to disk. Their exact render snapshot is part
 * of the key; they can warm the display but can never satisfy engine work. */
export function cachedDisplayDescriptor(kind: 'print' | 'original', s: SessionState, tier: 'full' | 'live' = 'full', preview = previewEdge()): DisplayCacheDescriptor | null {
  if (!s.selection || s.batchExporting || !s.view.fit || s.tool === 'crop' || s.pairPlacing || s.sidecar.placementNeedsFit) return null;
  // A cached frame cannot establish that the pinned pack is still usable.
  if (kind === 'print' && s.sidecar.adjustments.lookLut?.strength) return null;
  if (kind === 'print' && s.sidecar.noFilm && !s.gate.noFilm) return null;
  const canonicalDecode = (d: DecodeSettings) => modeOf(d) === 'As Shot' ? { ...d, temperature: 0, tint: 0 } : d;
  const pair = s.pair ? { ...pairSnapshotFor(s.pair, s.sidecar.params),
    left: s.pair.left ? { ...s.pair.left, decode: canonicalDecode(s.pair.left.decode) } : null,
    right: s.pair.right ? { ...s.pair.right, decode: canonicalDecode(s.pair.right.decode) } : null } : null;
  const longEdge = Math.min(Math.max(preview, s.canvasPx.width, s.canvasPx.height), s.maxTextureSize ?? 16384);
  const bypassFilm = kind === 'print' && effectiveNoFilm(s);
  const profilePacks = kind === 'print' && !bypassFilm ? profileRefs(s.sidecar) : [];
  const processVersion = renderProcessVersion(s.sidecar, s.hello?.process_versions ?? legacyProcessVersions);
  return { kind, sources: [s.selection, ...(s.pair ? PAIR_SIDES.flatMap((side) => s.pair![side] ? [s.pair![side]!.path] : []) : [])],
    configuration: { version: kind === 'print' ? 4 : 3, decode: canonicalDecode(s.sidecar.decode), pair, display: s.displaySpace,
      ...(kind === 'print' && shouldMapOutputGamut(s, processVersion, bypassFilm) ? { outputGamut: true } : {}),
      ...(kind === 'print' && s.softProof.enabled ? { softProof: s.softProof.targetColorSpace } : {}),
      format: kind === 'print' ? (s.softProof.enabled ? 'rgba8' : viewFormatFor(s, tier, longEdge, preview)) : 'rgba8', longEdge,
      ...(kind === 'print' || pair ? { params: previewParams(s, s.sidecar.params, preview) } : {}),
      ...(profilePacks.length ? { profilePacks } : {}),
      ...(kind === 'print' ? { tier, noFilm: bypassFilm, adjustments: s.sidecar.adjustments,
        ...(processVersion !== 1 ? { processVersion } : {}),
        ...(s.sidecar.retouch?.length ? { retouch: wireRetouchOps(s.sidecar.retouch) } : {}),
        geometry: canvasGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, bypassFilm),
        sourceGeometry: sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, bypassFilm) ?? GEOMETRY_DEFAULT } : {}),
    } };
}
