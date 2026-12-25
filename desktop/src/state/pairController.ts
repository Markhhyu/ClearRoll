// Owns the half-frame document and editor actions. The session supplies
// shared save, render, undo and navigation effects at its composition root.
import { outputSize } from '@shared/geometry';
import { edgeEffective } from '@shared/filmEdge';
import { FILM_FRAME_CUSTOM, SCENE_LATITUDE_DEFAULT, jsonEqual, type FilmParams } from '@shared/params';
import {
  PAIR_SIDES, encodePair, isPairPath, newHole, newPair, pairRects, pairWithMeterReadings,
  resolvePairParams, type HalfFramePair, type PairLayer, type PairPlacement, type PairSide,
} from '@shared/pair';
import type { PairInfo } from '@shared/protocol';
import { decodeSidecar, encodeSidecar, newSidecar, renderProcessVersion, type DecodeSettings, type Sidecar } from '@shared/sidecar';
import { t } from '../i18n';
import { dirName, platform } from '../platform';
import { savedSidecarToken } from './sidecarPersistence';
import { hostPort } from '../ports/host';
import { pairFocus } from './film';
import { createPairActions, type PairActionDeps } from './pair';
import { renderScheduler } from './renderScheduler';
import type { SessionState, Tool } from './session';

type PairControllerState = Pick<SessionState,
  'hello' | 'catalog' | 'gate' | 'folder' | 'frames' | 'selection' | 'picked' | 'sidecar' |
  'pair' | 'pairInfo' | 'pairLayer' | 'pairPlacing' | 'nativeSize' | 'tool' | 'batchExporting' | 'autoLevelStatus'>;

interface PairControllerDeps extends PairActionDeps<PairControllerState> {
  flushSave(): Promise<boolean>;
  newEditorSidecar(path: string): Sidecar;
  select(path: string): Promise<void>;
  saveFrameOrder(): void;
  setTool(tool: Tool): void;
  noteError(action: string, error: unknown): void;
  scheduleLatitudeRefresh(): void;
  closeEngineSession(): Promise<void>;
  hostProcessVersions(): Parameters<typeof renderProcessVersion>[1];
  pairSourceSidecars: Map<string, Sidecar>;
  pendingPairDecodes: Map<string, DecodeSettings>;
  documentEpoch(): number;
}

export type PairController = ReturnType<typeof createPairController>;

export function createPairController(deps: PairControllerDeps) {
  const {
    get, set, flushSave, newEditorSidecar, select, saveFrameOrder, setTool, noteError,
    scheduleLatitudeRefresh, closeEngineSession, hostProcessVersions, pairSourceSidecars,
    pendingPairDecodes, documentEpoch, scheduleSave, requestPrint,
  } = deps;
  const { updatePair } = createPairActions(deps);
  const pairHoleGeneration = { left: 0, right: 0 };

  function canMakePair(): boolean {
    const s = get();
    return !s.batchExporting && !!s.hello?.methods?.includes('open_pair') && !!s.hello?.methods?.includes('update_pair')
      && s.frames.some((f) => !isPairPath(f.path));
  }

  async function makePair(enter = false) {
    if (!canMakePair()) return;
    if (!await flushSave()) return;
    const s = get(), picked = enter && s.selection ? [s.selection] : s.frames.filter((f) => s.picked.includes(f.path) && !isPairPath(f.path)).slice(0, 2).map((f) => f.path);
    const anchor = picked[0] ?? s.frames.find((f) => !isPairPath(f.path))?.path;
    if (!anchor) return;
    try {
      const hole = async (path: string) => {
        const raw = path === s.selection ? encodeSidecar(s.sidecar) : await platform().sidecarLoad(path);
        const own = raw ? decodeSidecar(raw) : newEditorSidecar(path);
        return { ...newHole(path), decode: own.decode, geometry: own.geometry };
      };
      const ownRaw = anchor === s.selection ? encodeSidecar(s.sidecar) : await platform().sidecarLoad(anchor);
      const own = ownRaw ? decodeSidecar(ownRaw) : newEditorSidecar(anchor);
      const size = anchor === s.selection ? s.nativeSize : await hostPort().probe(anchor).then((r) => ({ width: r.width, height: r.height })).catch(() => null);
      const pair = { ...newPair(dirName(anchor)), left: picked[0] ? await hole(picked[0]) : null, right: picked[1] ? await hole(picked[1]) : null,
        turned: size ? outputSize(own.geometry, size).width > outputSize(own.geometry, size).height : false,
        onStrip: enter && edgeEffective(own.params.filmEdge, s.gate) };
      const sidecar: Sidecar = { ...newSidecar(), state: 'stale', params: { ...own.params, autoExposure: false, exposureCompensationEV: 0,
        filmFrame: FILM_FRAME_CUSTOM.id, filmSide: 'long', sideLengthMM: 24,
        filmEdge: { ...(enter ? own.params.filmEdge : newSidecar().params.filmEdge), pair: true, format: '135_half', seeded: false },
        dateBack: { ...own.params.dateBack, textB: '' }, sceneLatitude: { ...SCENE_LATITUDE_DEFAULT }, sceneLatitudeOther: { ...SCENE_LATITUDE_DEFAULT }, placementIsRight: false,
      } };
      sidecar.params = resolvePairParams(sidecar.params, pair, null, null, s.catalog);
      const entry = await platform().pairCreate(pair.folder, encodePair(pair));
      await platform().sidecarSave(entry.path, encodeSidecar(sidecar));
      if (get().selection !== s.selection || get().folder !== s.folder) return;
      const frames = [...get().frames], at = frames.findIndex((f) => f.path === anchor);
      frames.splice(at < 0 ? frames.length : at + 1, 0, entry);
      set({ frames, picked: [entry.path] }); saveFrameOrder();
      await select(entry.path);
      if (get().selection === entry.path && pair.left && !pair.right) setPairLayer('right');
    } catch (e) { noteError(t('session.creatingHalfFramePair'), e); }
  }

  function adoptPairMeterReadings(requested: HalfFramePair, info: PairInfo | undefined, requestedMethod: FilmParams['autoExposureMethod']) {
    const s = get(); if (!s.pair) return;
    const pair = pairWithMeterReadings(s.pair, requested, info, s.sidecar.params.autoExposureMethod, requestedMethod);
    if (pair !== s.pair) { set({ pair }); scheduleSave(); }
  }

  function setPairLayer(pairLayer: PairLayer) {
    const s = get(); if (!s.pair || s.pairLayer === pairLayer) return;
    if (s.tool === 'neutral' || s.tool === 'layer2-neutral') setTool('select');
    set({ pairLayer, pairPlacing: false });
    if (pairLayer !== 'film' && s.sidecar.params.placementIsRight !== (pairLayer === 'right')) {
      const p = s.sidecar.params;
      set({ sidecar: { ...s.sidecar, params: { ...p, sceneLatitude: p.sceneLatitudeOther, sceneLatitudeOther: p.sceneLatitude, placementIsRight: pairLayer === 'right' } } });
      scheduleSave(); scheduleLatitudeRefresh(); // only the selected UI curve changes; the wire stays identical
    }
  }

  async function writePairDecode(path: string, decode: DecodeSettings): Promise<void> {
    // Keep each hole's original revision token. A fresh background read must
    // not authorize this older editing snapshot to overwrite an external edit.
    const epoch = documentEpoch();
    let own = pairSourceSidecars.get(path);
    if (!own) {
      const raw = await platform().sidecarLoad(path);
      if (documentEpoch() !== epoch) return;
      own = raw ? decodeSidecar(raw) : newEditorSidecar(path);
      pairSourceSidecars.set(path, own);
    }
    renderProcessVersion(own, hostProcessVersions());
    const next = { ...own, decode, state: own.state === 'processed' ? 'stale' as const : own.state };
    const saved = await platform().sidecarSave(path, encodeSidecar(next));
    if (documentEpoch() !== epoch || pairSourceSidecars.get(path) !== own) return;
    const token = savedSidecarToken(saved);
    pairSourceSidecars.set(path, token ? { ...next, raw: { ...next.raw, _spkRevision: token } } : next);
  }

  async function setPairDecode(fn: (d: DecodeSettings) => DecodeSettings) {
    const s = get(), side = pairFocus(s), hole = side ? s.pair?.[side] : null;
    if (!hole || !side || s.batchExporting) return;
    const next = fn(hole.decode); if (jsonEqual(next, hole.decode)) return;
    updatePair((p) => ({ ...p, [side]: { ...p[side]!, decode: next } }), { defer: true });
    pendingPairDecodes.set(hole.path, next);
    await flushSave();
  }

  function setPairPlacement(side: PairSide, fn: (p: PairPlacement) => PairPlacement, defer = true, coalesce = false) {
    updatePair((p) => p[side] ? { ...p, [side]: { ...p[side], placement: fn(p[side]!.placement) } } : p, { defer, coalesce });
  }

  function commitPairPlacement() {
    if (renderScheduler.pairPending()) { renderScheduler.clearPair(); requestPrint(false); }
  }

  async function choosePairHole(side: PairSide) {
    const path = (await platform().pickFiles(t('session.chooseAHalfFramePhotograph')))[0];
    if (path) await setPairHole(side, path);
  }

  function togglePairPlacing() {
    const s = get(); if (!s.pair || s.batchExporting) return;
    if (s.pairPlacing) {
      set({ pairPlacing: false });
      commitPairPlacement();
      return;
    }
    const side = pairFocus(get()); if (!side || s.pairInfo?.[side]?.available === false) return;
    setPairLayer(side); set({ pairPlacing: true, tool: 'select' });
  }

  async function setPairHole(side: PairSide, path: string | null) {
    const s = get(); if (!s.pair || s.batchExporting || (path && isPairPath(path))) return;
    const generation = ++pairHoleGeneration[side];
    try {
      let hole = null;
      let sourceSidecar: Sidecar | null = null;
      if (path) {
        const raw = await platform().sidecarLoad(path); const own = raw ? decodeSidecar(raw) : newEditorSidecar(path);
        sourceSidecar = own;
        hole = { ...newHole(path), decode: own.decode, geometry: own.geometry };
      }
      if (get().selection !== s.selection || generation !== pairHoleGeneration[side]) return;
      if (path && sourceSidecar) pairSourceSidecars.set(path, sourceSidecar);
      updatePair((p) => ({ ...p, [side]: hole }), { step: true });
      const sc = get().sidecar, key = (side === 'right') === sc.params.placementIsRight ? 'sceneLatitude' : 'sceneLatitudeOther';
      set({ sidecar: { ...sc, params: { ...sc.params, [key]: { ...SCENE_LATITUDE_DEFAULT } } }, pairLayer: side, pairPlacing: false });
      scheduleSave(); requestPrint(false);
    } catch (e) { noteError(t('session.replacingPairFrame'), e); }
  }

  function swapPairHoles() {
    updatePair((p) => ({ ...p, left: p.right, right: p.left }), { step: true });
    const s = get(), p = s.sidecar.params;
    if (s.pair) { set({ sidecar: { ...s.sidecar, params: { ...p, sceneLatitude: p.sceneLatitudeOther, sceneLatitudeOther: p.sceneLatitude } } }); scheduleSave(); requestPrint(false); }
  }

  function pairCanvasRects() {
    const s = get(); if (!s.pair) return null;
    if (edgeEffective(s.sidecar.params.filmEdge, s.gate)) {
      const gates = s.pairInfo?.gates;
      if (gates?.length !== 2) return null;
      const [left, right] = [...gates].sort((a, b) => s.pair!.turned ? a.y - b.y : a.x - b.x);
      return { left: left!, right: right! };
    }
    return pairRects(s.pair);
  }

  function pairComplete(s = get()) {
    return !s.pair || PAIR_SIDES.every((side) => !!s.pair![side] && s.pairInfo?.[side]?.available === true);
  }

  async function removePair() {
    const s = get(); if (!s.pair || !s.selection || s.batchExporting) return;
    try {
      if (!await flushSave()) return;
      await platform().pairDelete(s.selection); await closeEngineSession();
      const frames = get().frames.filter((f) => f.path !== s.selection);
      set({ frames, selection: null, picked: [], pair: null, pairInfo: null, pairLayer: 'film', pairPlacing: false,
        autoLevelStatus: { phase: 'idle' } });
      if (frames[0]) await select(frames[0].path);
    } catch (e) { noteError(t('session.removingPair'), e); }
  }

  function invalidatePairHoles() {
    pairHoleGeneration.left++;
    pairHoleGeneration.right++;
  }

  return {
    invalidatePairHoles, canMakePair, makePair, adoptPairMeterReadings, setPairLayer, writePairDecode, setPairDecode,
    setPairPlacement, commitPairPlacement, choosePairHole, togglePairPlacing, setPairHole,
    swapPairHoles, pairCanvasRects, pairComplete, removePair, updatePair,
  };
}
