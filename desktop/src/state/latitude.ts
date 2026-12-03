// Owns the scene placement probe, stale replies and its deferred fit.
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { geometryInNegative, sourceGeometryFor } from '@shared/filmEdge';
import { pairFitRegion, type HalfFramePair } from '@shared/pair';
import { SCENE_LATITUDE_DEFAULT, type FeatureGate, type FilmParams } from '@shared/params';
import type { HelloResult, WireParams } from '@shared/protocol';
import type { Sidecar } from '@shared/sidecar';
import { applyLatitudeFit, fitPlacement, latitudeRequest, measuredFromReply, placementIntent, placementLanding, placementWindow,
  type LatitudeReply, type PlacementIssue, type PlacementSide, type PlacementWindow } from '@shared/latitude';
import { hostPort } from '../ports/host';
import { tz } from '../i18n';
import { hostMessage } from '../i18n/hostMessages';

export interface LatitudeState {
  reply: LatitudeReply | null;
  session: string | null;
  frame: string | null;
  stamp: string | null;
  failure: string | null;
  refusal: PlacementIssue | null;
}
const EMPTY_LATITUDE: LatitudeState = { reply: null, session: null, frame: null, stamp: null, failure: null, refusal: null };

export const LATITUDE_INITIAL = { latitude: EMPTY_LATITUDE };

interface LatitudeModel {
  latitude: LatitudeState;
  sidecar: Sidecar;
  pair: HalfFramePair | null;
  engineSession: string | null;
  selection: string | null;
  gate: FeatureGate;
  hello: HelloResult | null;
  tool: string;
  batchExporting: boolean;
  redecoding: boolean;
}

interface LatitudeDeps {
  get(): LatitudeModel;
  set(patch: Partial<Pick<LatitudeModel, 'latitude' | 'sidecar'>>): void;
  decodePending(): boolean;
  pairPending(): boolean;
  renderInFlight(): boolean;
  wireParams(params: FilmParams): WireParams;
  pushUndo(): void;
  setParams(edit: (params: FilmParams) => FilmParams): void;
  scheduleSave(): void;
  requestPrint(): Promise<void>;
}

export function createLatitudeActions({ get, set, decodePending, pairPending, renderInFlight,
  wireParams, pushUndo, setParams, scheduleSave, requestPrint }: LatitudeDeps) {
  let latitudeTimer: ReturnType<typeof setTimeout> | null = null;
  let latitudeGeneration = 0;
  let placementTask: number | null = null;
  let placementTaskGeneration = 0;

  /** The measured scene is independent of its applied placement. Keep it while
   * a knob moves, but never fit a new stock/exposure/decode against old data. */
  function latitudeStamp(p: FilmParams): string {
    const { sceneLatitude, ...rest } = p;
    return JSON.stringify({ ...rest, norm: sceneLatitude.norm, shadowPercentile: sceneLatitude.shadowPercentile,
      highlightPercentile: sceneLatitude.highlightPercentile, decode: get().sidecar.decode,
      sourceGeometry: sourceGeometryFor(p, get().sidecar.geometry, get().gate), pair: get().pair });
  }

  function clearLatitude() {
    if (latitudeTimer) clearTimeout(latitudeTimer);
    latitudeTimer = null;
    latitudeGeneration++;
    placementTaskGeneration++;
    placementTask = null;
    set({ latitude: EMPTY_LATITUDE });
  }

  function canMeasureLatitude(): boolean {
    const s = get();
    return !s.sidecar.noFilm && !!s.engineSession && !!s.selection && !s.batchExporting && !s.redecoding && !decodePending() && !pairPending() && !renderInFlight()
      && !(s.tool === 'crop' && geometryInNegative(s.sidecar.params, s.gate))
      && !!s.hello?.methods?.includes('scene_latitude');
  }

  /** Exposed for diagnostics/tests too; refuses to let a stale RPC replace a
   * newer frame, decode or edit. A probe never commits a parameter. */
  async function refreshLatitude(): Promise<LatitudeReply | null> {
    if (!canMeasureLatitude()) return null;
    const s = get(), sid = s.engineSession!, frame = s.selection!;
    const params = JSON.stringify(s.sidecar.params), stamp = latitudeStamp(s.sidecar.params);
    const gen = ++latitudeGeneration;
    const current = () => gen === latitudeGeneration && get().engineSession === sid && get().selection === frame
      && JSON.stringify(get().sidecar.params) === params && latitudeStamp(get().sidecar.params) === stamp;
    try {
      const reply = await hostPort().sceneLatitude(sid, { ...latitudeRequest(s.sidecar.params.sceneLatitude),
        ...(s.pair ? { region: pairFitRegion(s.pair, s.sidecar.params.placementIsRight) } : {}),
      }, {
        params: wireParams(s.sidecar.params),
        source_geometry: sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate) ?? GEOMETRY_DEFAULT,
      }) as unknown as LatitudeReply;
      if (!current()) return null;
      if (!measuredFromReply(reply) || !reply.medium || !Array.isArray(reply.scene?.histogram?.fractions))
        throw new Error(tz('The engine returned an incomplete latitude measurement.', '引擎返回的宽容度测量不完整。'));
      set({ latitude: { ...get().latitude, reply, session: sid, frame, stamp, failure: null } });
      return reply;
    } catch (e) {
      if (!current()) return null;
      const text = e instanceof Error ? e.message : String(e);
      const failure = text.includes('boundaries do not lie inside')
        ? tz('This film/paper pair has no measurable latitude inside the probe range.', '此胶片与相纸组合的宽容度超出测量范围。')
        : text.includes('no positive pixels') ? tz('This frame contains no positive light to measure.', '此照片没有可测量的正光照像素。') : hostMessage(text);
      set({ latitude: { ...get().latitude, reply: null, session: sid, frame, stamp, failure } });
      return null;
    }
  }

  function scheduleLatitudeRefresh() {
    if (latitudeTimer) clearTimeout(latitudeTimer);
    latitudeTimer = setTimeout(() => {
      latitudeTimer = null;
      void (async () => { if (!await resolvePendingPlacement()) await refreshLatitude(); })();
    }, 250);
  }

  function placementReady(): boolean {
    const s = get(), l = s.latitude;
    return !s.sidecar.noFilm && !!s.gate.sceneLatitude && !s.batchExporting && !s.redecoding && !decodePending()
      && !(s.sidecar.params.digitalIntermediate && !s.sidecar.params.scanFilm)
      && l.session === s.engineSession && l.frame === s.selection && l.stamp === latitudeStamp(s.sidecar.params)
      && measuredFromReply(l.reply) !== null;
  }

  function currentPlacementWindow(side: PlacementSide): PlacementWindow | null {
    if (!placementReady()) return null;
    const s = get(), base = s.sidecar.params.sceneLatitude;
    return placementWindow(measuredFromReply(s.latitude.reply)!, side,
      side === 'highlight' ? base.shadowPullBack : base.highlightPullBack, base);
  }

  function resetScenePlacement() {
    const s = get();
    if (s.batchExporting || !s.gate.sceneLatitude) return;
    if (s.sidecar.placementNeedsFit) pushUndo();
    set({ sidecar: { ...s.sidecar, placementNeedsFit: false }, latitude: { ...s.latitude, refusal: null } });
    setParams((p) => ({ ...p, sceneLatitude: { ...SCENE_LATITUDE_DEFAULT } }));
    scheduleSave();
  }

  function placeScene(side: PlacementSide, value: number) {
    if (!Number.isFinite(value) || !placementReady()) return;
    const s = get(), base = s.sidecar.params.sceneLatitude;
    const landed = placementLanding(currentPlacementWindow(side)!, Math.max(0, value));
    const h = side === 'highlight' ? landed.value : base.highlightPullBack;
    const sh = side === 'shadow' ? landed.value : base.shadowPullBack;
    if (h === 0 && sh === 0) {
      resetScenePlacement();
      set({ latitude: { ...get().latitude, refusal: landed.issue } });
      return;
    }
    const result = fitPlacement(measuredFromReply(s.latitude.reply)!, h, sh, base);
    if (result.issue) { set({ latitude: { ...s.latitude, refusal: result.issue } }); return; }
    if (s.sidecar.placementNeedsFit) pushUndo();
    set({ sidecar: { ...s.sidecar, placementNeedsFit: false }, latitude: { ...s.latitude, refusal: landed.issue } });
    setParams((p) => ({ ...p, sceneLatitude: result.placed }));
  }

  async function resolvePendingPlacement(): Promise<boolean> {
    const s = get();
    if (!s.sidecar.placementNeedsFit || !s.gate.sceneLatitude || placementTask !== null || !canMeasureLatitude()
      || (s.sidecar.params.digitalIntermediate && !s.sidecar.params.scanFilm)) return false;
    const token = ++placementTaskGeneration;
    placementTask = token;
    const sid = s.engineSession, frame = s.selection, want = s.sidecar.params.sceneLatitude;
    const params = JSON.stringify(s.sidecar.params), stamp = latitudeStamp(s.sidecar.params);
    try {
      const reply = await refreshLatitude();
      const now = get();
      if (token !== placementTaskGeneration || now.engineSession !== sid || now.selection !== frame
        || !now.sidecar.placementNeedsFit || JSON.stringify(now.sidecar.params) !== params
        || latitudeStamp(now.sidecar.params) !== stamp) return false;
      // An obsolete probe is neither a refusal nor permission to discard intent.
      if (!reply && !now.latitude.failure) return false;
      const placed = reply ? applyLatitudeFit(want, reply.fit) : null;
      const resolved = placed ?? { ...placementIntent(want), highlightPullBack: 0, shadowPullBack: 0 };
      const refusal = placed ? null : reply?.fit.issues[0] ?? { code: 'measurement_failed', side: 'both',
        message: now.latitude.failure ?? tz('The placement could not be fitted.', '场景置位无法拟合。') };
      // This is the second half of Paste, not a new undo step. The existing undo
      // snapshot and the target's sidecar stay authoritative throughout the RPC.
      set({ sidecar: { ...now.sidecar, params: { ...now.sidecar.params, sceneLatitude: resolved }, placementNeedsFit: false },
        latitude: { ...now.latitude, refusal } });
      scheduleSave();
      void requestPrint();
      return true;
    } finally {
      if (placementTask === token) placementTask = null;
    }
  }

  return { clearLatitude, refreshLatitude, scheduleLatitudeRefresh, placementReady, currentPlacementWindow,
    resetScenePlacement, placeScene, resolvePendingPlacement, placementPending: () => placementTask !== null };
}
