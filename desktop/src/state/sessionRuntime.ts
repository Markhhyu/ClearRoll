import { delta as paramsDelta, type FilmParams } from '@shared/params';
import type { WireParams } from '@shared/protocol';
import { pairSnapshotFor, pairWithMeterReadings, type HalfFramePair } from '@shared/pair';
import { canvasGeometryFor, geometryInNegative, sourceGeometryFor } from '@shared/filmEdge';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { renderProcessVersion, type PackRef, type Sidecar } from '@shared/sidecar';
import { shouldMapPrintGamut } from '@shared/printGamut';
import { hostPort, type HostImage } from '../ports/host';
import { platform } from '../platform';
import { t } from '../i18n';
import { displayCacheKey, forgetDisplayMemoryCache, peekDisplayCache, type DisplayCacheDescriptor } from './displayCache';
import { frameImages } from './frames';
import { markRegion, planViewport, publishPrint } from './viewportDetail';
import { navigationV2 } from './navigationRequests';
import { renderScheduler } from './renderScheduler';
import { finishRender, nextRenderTraceId, recordRender } from './telemetry';
import type { SessionState } from './session';

export type PrintOptions = { full?: boolean; longEdge?: number };

export interface RenderSyncState {
  sentParams: FilmParams | null;
  sentPair: string | null;
  configuredProfileRefKey: string | null;
  pendingFullDecode: string | null;
}

type RenderTier = 'live' | 'full';

interface SessionRuntimeDeps {
  get(): SessionState;
  getForView(): SessionState;
  set(patch: Partial<SessionState>): void;
  sync: RenderSyncState;
  hostViews(): boolean;
  hostProcessVersions(state?: Pick<SessionState, 'hello'>): readonly number[];
  viewLongEdge(state: SessionState): number;
  viewFormatFor(state: SessionState, tier: RenderTier, edge: number): 'rgba8' | 'rgba16';
  previewEdge(): number;
  cameraDescriptor(path: string): DisplayCacheDescriptor;
  cachedDisplayDescriptor(kind: 'print', state: SessionState, tier?: RenderTier): DisplayCacheDescriptor | null;
  cacheDisplay(key: string | null, image: HostImage, nativeSize: SessionState['nativeSize'], retain: boolean): void;
  wireParams(params: FilmParams): WireParams;
  resolveProfileRoots(refs: PackRef[]): Promise<{ roots: string[]; missing: PackRef[] }>;
  reportStaleProfiles(missing: PackRef[]): void;
  foregroundWork(): void;
  resumePreviewsWhenIdle(): void;
  flushSave(): Promise<boolean>;
  resolveCurrentFilmEdge(): void;
  adoptPairMeterReadings(pair: HalfFramePair, info: NonNullable<SessionState['pairInfo']> | undefined, method: FilmParams['autoExposureMethod']): void;
  refreshOriginal(): void;
  notePrintCommitted(session: string, image: NonNullable<typeof frameImages.print>): Partial<Pick<SessionState, 'lastError' | 'status'>> | undefined;
  notePairExposure(state: SessionState): void;
  noteError(operation: string, reason: unknown, tier: RenderTier): void;
  refreshExposureReading(generation: number): Promise<void>;
  resolvePendingPlacement(): Promise<boolean>;
  upgradeDecode(): void;
  refreshThumb(): Promise<void>;
  scheduleLatitudeRefresh(): void;
}

/** While object-removal brushing is active on a single photo, bypass film simulation temporarily without mutating sidecar.noFilm. */
export const effectiveNoFilm = (
  s: Pick<SessionState, 'sidecar' | 'pair' | 'retouchActive' | 'gate'>,
): boolean => !s.pair && s.gate.noFilm && (s.sidecar.noFilm || s.retouchActive);

/** Both the render request and warm-frame identity use this decision. PV2
 * already applies output mapping. A proof owns its own target and depth. */
export function shouldMapOutputGamut(s: SessionState, processVersion: number, bypassFilm: boolean): boolean {
  return !s.softProof.enabled && shouldMapPrintGamut(s.hello, s.displaySpace, processVersion,
    s.sidecar.params, !!s.pair, bypassFilm);
}

/** A pan may only expedite a request the host can satisfy with a detail tile. */
export function printViewport(s: SessionState) {
  return frameImages.print && !sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, effectiveNoFilm(s))
    ? planViewport(s) : null;
}

export const profileRefs = (sidecar: Sidecar) => [sidecar.packs?.film, sidecar.packs?.print]
  .filter((ref): ref is PackRef => !!ref);
export const profileRefKey = (refs: PackRef[]) => refs.map(({ id, version }) => `${id}@${version}`).join('|');

export function createSessionRuntime({
  get, getForView, set, sync, hostViews, hostProcessVersions, viewLongEdge, viewFormatFor, previewEdge,
  cameraDescriptor, cachedDisplayDescriptor, cacheDisplay, wireParams, resolveProfileRoots, reportStaleProfiles,
  foregroundWork, resumePreviewsWhenIdle, flushSave, resolveCurrentFilmEdge, adoptPairMeterReadings, refreshOriginal,
  notePrintCommitted, notePairExposure, noteError, refreshExposureReading, resolvePendingPlacement, upgradeDecode,
  refreshThumb, scheduleLatitudeRefresh,
}: SessionRuntimeDeps) {
  // A single native render is in flight. New edits replace the pending view
  // request, and a compatible full-resolution render follows the live frame.
  let liveDisplayKey: { session: string; key: string } | null = null;
  let pendingLive: { traceId: string; image: HostImage; size: SessionState['nativeSize'] } | null = null;
  let activeRender: { sid: string; id: string } | null = null;
  function discardPendingPreview(): void {
    pendingLive = null;
    const token = activeRender;
    if (!token) return;
    activeRender = null;
    void Promise.resolve(hostPort().cancel?.(token.sid, token.id)).catch(() => {});
  }

  async function renderForView(sid: string, tier: 'live' | 'full', gen: number, scheduledAt: number, reprint = false,
                               longEdgeOverride?: number) {
    const s = getForView();
    if (s.sidecar.noFilm && (s.pair || !s.gate.noFilm || !hostViews()))
      throw new Error(t('session.thisEngineOrHalfFramePairCannot'));
    if (!hostViews()) return hostPort().render(sid, tier, { reprint });
    if (tier === 'full' && s.pair) await flushSave();
    const descriptor = cachedDisplayDescriptor('print', s, tier);
    const keyTask = descriptor ? displayCacheKey(descriptor) : Promise.resolve(null);
    const fullDescriptor = tier === 'live' ? cachedDisplayDescriptor('print', s) : null;
    // Only full frames need a key before dispatch (native retention). Let
    // the first live render overlap the potentially cold engine fingerprint.
    const keysReady = Promise.all([keyTask,
      fullDescriptor ? displayCacheKey(fullDescriptor) : keyTask,
      tier === 'full' && !s.pair && s.selection ? displayCacheKey(cameraDescriptor(s.selection)) : null]);
    const [cacheKey, , cameraKey] = tier === 'full' ? await keysReady : [null, null, null];
    if (gen !== renderScheduler.current || get().engineSession !== sid) throw new Error('Superseded display request');
    const traceId = nextRenderTraceId();
    const bypassFilm = effectiveNoFilm(s);
    const processVersion = renderProcessVersion(s.sidecar, hostProcessVersions(s));
    const edge = longEdgeOverride ?? viewLongEdge(s);
    const softProofActive = s.softProof.enabled && !!s.hello?.view_options?.includes('export_intent');
    const renderStarted = performance.now();
    const region = tier === 'full' ? printViewport(s) : null;
    const token = tier === 'full' || navigationV2(s.hello) ? { sid, id: `preview-${traceId}` } : null;
    let image;
    try {
      activeRender = token;
      const render = (tile: typeof region) => hostPort().renderView(sid, tier, { adjustments: s.sidecar.adjustments, trace_id: traceId,
        ...(token ? { progress_id: token.id } : {}),
        process_version: processVersion,
        ...(shouldMapOutputGamut(s, processVersion, bypassFilm) ? { output_gamut: true } : {}),
        cache_display_frame: !tile && tier === 'full' && cacheKey !== null,
        ...(tile ? { viewport_roi: tile } : {}),
        ...(bypassFilm ? { no_film: true } : {}),
        ...(softProofActive ? { export_intent: true, color_space: s.softProof.targetColorSpace } : {}),
        geometry: s.tool === 'crop' ? GEOMETRY_DEFAULT : canvasGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, bypassFilm),
        source_geometry: sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, bypassFilm) ?? GEOMETRY_DEFAULT,
        display: s.displaySpace, generation: gen, long_edge: tile ? 0 : edge,
        format: tile || softProofActive ? 'rgba8' : viewFormatFor(s, tier, edge) });
      try {
        image = await render(region);
        if (region) markRegion(image, region);
      } catch (error) {
        if (!region || activeRender !== token || gen !== renderScheduler.current || get().engineSession !== sid ||
            (error instanceof Error && 'code' in error && error.code === 'cancelled')) throw error;
        platform().log('info', 'session: retrying without viewport_roi');
        image = await render(null);
      }
    } catch (error) {
      if (token && activeRender !== token)
        platform().log('info', `session: ${tier} render superseded after ${Math.round(performance.now() - renderStarted)} ms`);
      throw error;
    } finally {
      if (activeRender === token) activeRender = null;
    }
    const received = performance.now();
    const requestMs = Math.round(received - renderStarted);
    const trace = image.trace;
    recordRender({
      tier, width: image.width, height: image.height, format: image.format, ms: image.ms,
      reprinted: image.reprinted, requestMs, at: Date.now(), traceId, status: 'ready',
      schedule_ms: renderStarted - scheduledAt,
      ...(trace ? { engine_ms: trace.engineMs, transport_ms: trace.transportMs, engine_stages_ms: trace.stages } : {}),
    }, image, received);
    if (tier === 'full' || requestMs >= 1000) {
      const slow = tier !== 'full';
      const details = ' ' + JSON.stringify({ schedule_ms: Math.round(renderStarted - scheduledAt),
        superseded: gen !== renderScheduler.current || get().engineSession !== sid,
        engine_ms: trace?.engineMs, transport_ms: trace?.transportMs, stages_ms: trace?.stages });
      platform().log(slow ? 'warn' : 'info',
        `session: ${slow ? 'slow ' : ''}render_view ${tier} ${image.width}x${image.height} request ${requestMs} ms${details}`);
    }
    if (gen === renderScheduler.current && get().engineSession === sid) {
      const updates: Partial<SessionState> = {};
      if (image.pairInfo) updates.pairInfo = image.pairInfo;
      const nextStats = softProofActive ? (image.proofStats ?? null) : null;
      if (get().softProofStats !== nextStats) updates.softProofStats = nextStats;
      if (Object.keys(updates).length) set(updates);
    }
    if (gen === renderScheduler.current && get().engineSession === sid) {
      if (tier === 'full') {
        pendingLive = null;
        if (liveDisplayKey?.session === sid) { forgetDisplayMemoryCache(liveDisplayKey.key); liveDisplayKey = null; }
        forgetDisplayMemoryCache(cameraKey);
        if (!region) cacheDisplay(cacheKey, image, s.nativeSize, true);
      } else {
        // Hold at most one live image during slow I/O. Never repopulate RAM
        // after a full frame replaced it, or after switching photos.
        pendingLive = { traceId, image, size: s.nativeSize };
        void keysReady.then(([key, fullKey]) => {
          if (pendingLive?.traceId !== traceId) return;
          const live = pendingLive;
          pendingLive = null;
          if (!key || gen !== renderScheduler.current || get().engineSession !== sid) return;
          liveDisplayKey = { session: sid, key };
          cacheDisplay(key, live.image, live.size, !peekDisplayCache(fullKey));
        });
      }
    }
    return image;
  }

  let detailedGeneration = -1;
  // A quiet-window full render reuses the current native settings. It must
  // never relabel the previous settings after set_params/update_pair failed.
  let syncedGeneration = -1;
  let pendingPrintOpts: PrintOptions = {};
  type Release = { at: number; session: SessionState['engineSession']; decode: SessionState['sidecar']['decode'] };
  let pendingRelease: Release | undefined;
  const detectedSubjectKeys = new Set<string>();

  function subjectDetectionKey(sid: string, s: Pick<SessionState, 'sidecar' | 'gate' | 'retouchActive' | 'pair' | 'tool'>): string {
    const bypassFilm = effectiveNoFilm(s);
    const geometry = s.tool === 'crop' ? GEOMETRY_DEFAULT : canvasGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, bypassFilm);
    return `${sid}|${JSON.stringify(geometry)}`;
  }

  let printScheduledAt = 0;

  function requestPrint(opts: PrintOptions = {}, scheduledAt = performance.now()): Promise<void> {
    pendingPrintOpts = opts;
    printScheduledAt = scheduledAt;
    pendingRelease = undefined;
    return runPendingPrint();
  }

  // A retry drains the same edit. Only a new request may clear a release
  // received while the previous live or full frame was in flight.
  async function runPendingPrint(): Promise<void> {
    renderScheduler.invalidate();
    discardPendingPreview();
    renderScheduler.clearFull();
    if (get().tool === 'crop' && geometryInNegative(get().sidecar.params, get().gate, get().sidecar.noFilm)) return;
    if (renderScheduler.inFlight) return;
    const sid = get().engineSession;
    if (!sid) return;
    foregroundWork();
    renderScheduler.inFlight = true;
    let attemptedGen = renderScheduler.current;
    let attemptedTier: RenderTier = 'live';
    let lastReqOpts = pendingPrintOpts;
    let triggeredFullDecode = false;
    try {
      for (;;) {
        const gen = renderScheduler.current;
        attemptedGen = gen;
        attemptedTier = 'live';
        const reqOpts = pendingPrintOpts;
        const scheduledAt = printScheduledAt;
        lastReqOpts = reqOpts;
        const current = get();
        if (current.engineSession !== sid) return;
        if (current.tool === 'crop' && geometryInNegative(current.sidecar.params, current.gate, current.sidecar.noFilm)) return;
        const refs = profileRefs(current.sidecar);
        const key = profileRefKey(refs);
        const reloadProfiles = key !== sync.configuredProfileRefKey;
        if (reloadProfiles) {
          const { roots, missing } = await resolveProfileRoots(refs);
          if (get().engineSession !== sid) return;
          if (gen !== renderScheduler.current) continue;
          if (missing.length) { reportStaleProfiles(missing); return; }
          // Any subsequent stock load must reinstall the right roots if this
          // transaction loses its generation or the native rebuild fails.
          sync.configuredProfileRefKey = null;
          await hostPort().setProfileRoots?.(roots);
          if (get().engineSession !== sid) return;
          if (gen !== renderScheduler.current) continue;
        }
        // A blocked profile must not cause unrelated render-time sidecar edits.
        resolveCurrentFilmEdge();
        const s = getForView();
        const want = s.sidecar.params;
        if (s.pair && JSON.stringify(pairSnapshotFor(s.pair, want)) !== sync.sentPair) {
          const snapshot = pairSnapshotFor(s.pair, want);
          const result = await hostPort().updatePair(sid, snapshot, wireParams(want),
            renderProcessVersion(get().sidecar, hostProcessVersions()));
          if (get().engineSession !== sid) return;
          sync.sentPair = JSON.stringify(pairWithMeterReadings(snapshot, snapshot, result.pair_info, want.autoExposureMethod));
          adoptPairMeterReadings(snapshot, result.pair_info, want.autoExposureMethod);
          sync.sentParams = want;
          if (gen !== renderScheduler.current) continue;
          set({ nativeSize: { width: result.width, height: result.height }, pairInfo: result.pair_info ?? null, metadata: result.metadata });
          refreshOriginal();
        }
        const d = sync.sentParams ? paramsDelta(want, sync.sentParams, s.gate, s.catalog) : { delta: wireParams(want), layers: new Set(['shoot']) };
        if (reloadProfiles) {
          // The native set_params checks for the presence of stock keys (not
          // a different ID) to reload roots. film_stock also drops cached
          // negatives, so a same-name version pin can't take the reprint path.
          Object.assign(d.delta, { film_stock: want.filmStock, print_stock: want.printStock });
          d.layers.add('shoot');
        }
        if (Object.keys(d.delta).length) {
          await hostPort().setParams(sid, d.delta);
          if (get().engineSession !== sid) return;
          sync.sentParams = want;
          if (reloadProfiles) {
            // A failed or superseded roots write is not a rebuilt pipeline.
            sync.configuredProfileRefKey = key;
            if (get().stalePacks.length) set({ stalePacks: [] });
          }
        }
        syncedGeneration = gen;
        const reprint = d.layers.size === 1 && d.layers.has('print');
        const interactive = reqOpts.full === false;
        const edge = viewLongEdge(s);
        // Once an image is visible, a zoom change must not replace it with the
        // host's bounded live raster. Active slider drags (`full: false`)
        // deliberately run on the fast live tier so zoomed adjustments stay
        // responsive (~10-25 ms/frame instead of 350-600 ms 33 MP full readbacks),
        // then settle back to full detail on release or after quiet.
        const detail = !interactive && hostViews() && !!frameImages.print && sync.pendingFullDecode !== sid
          && !s.view.fit && s.tool !== 'crop' && !!s.nativeSize
          && (edge === 0 ? Math.max(s.nativeSize.width, s.nativeSize.height) > previewEdge() : edge > previewEdge());
        const hasSubjectMask = (s.sidecar.adjustments.local ?? []).some((l) => l.kind === 'subject');
        const subjectKey = hasSubjectMask ? subjectDetectionKey(sid, s) : null;
        const detectingSubject = !!subjectKey && !detectedSubjectKeys.has(subjectKey);
        if (detectingSubject) {
          set({ subjectDetecting: true, ...(!get().lastError && { status: t('masksAndFrameTab.detectingSubject') }) });
        }
        attemptedTier = detail ? 'full' : 'live';
        const r = await renderForView(sid, attemptedTier, gen, scheduledAt, reprint, detail ? edge : reqOpts.longEdge);
        if (get().engineSession !== sid) {
          finishRender(r, 'stale');
          if (get().subjectDetecting) set({ subjectDetecting: false });
          return;
        }
        if (gen === renderScheduler.current) {
          if (subjectKey) {
            detectedSubjectKeys.add(subjectKey);
            if (detectedSubjectKeys.size > 64) detectedSubjectKeys.clear();
          }
          if (!publishPrint(r, get())) {
            finishRender(r, 'stale');
            break; // let the ordinary full pass request the visible region
          }
          if (detail) detailedGeneration = gen;
          const recovered = notePrintCommitted(sid, r);
          const now = get();
          const clearStatus = !now.lastError && (now.status === current.status ||
            (detectingSubject && now.status === t('masksAndFrameTab.detectingSubject')));
          set({ imageVersion: now.imageVersion + 1, badge: detail ? 'full' : 'preview', subjectDetecting: false,
            ...(clearStatus && { status: '' }), ...recovered });
          if (sync.pendingFullDecode === sid) {
            sync.pendingFullDecode = null;
            triggeredFullDecode = true;
            setTimeout(() => { if (get().engineSession === sid) upgradeDecode(); }, 0);
          }
          if (s.pair) notePairExposure(get());
          else await refreshExposureReading(gen);
        } else {
          finishRender(r, 'stale');
        }
        if (gen === renderScheduler.current) break;
      }
    } catch (e) {
      if (get().subjectDetecting) set({ subjectDetecting: false });
      if (get().engineSession === sid && attemptedGen === renderScheduler.current) noteError(t('session.render'), e, attemptedTier);
    } finally {
      if (get().subjectDetecting) set({ subjectDetecting: false });
      renderScheduler.inFlight = false;
      resumePreviewsWhenIdle();
      // An obsolete failure must neither overwrite the new frame's status nor
      // lose an edit which arrived while that failed request was in flight.
      if ((attemptedGen !== renderScheduler.current || get().engineSession !== sid) && get().engineSession && !get().batchExporting)
        void runPendingPrint();
    }
    if (await resolvePendingPlacement() || attemptedGen !== renderScheduler.current || get().engineSession !== sid) return;
    const release = pendingRelease;
    pendingRelease = undefined;
    if (!triggeredFullDecode && (release || lastReqOpts.full !== false || detailedGeneration === renderScheduler.current))
      scheduleFull(release);
  }

  function scheduleLocalFull() {
    renderScheduler.scheduleLocalFull(() => {
      if (!renderScheduler.inFlight && !get().batchExporting) scheduleFull();
    });
  }

  /** Release an interactive slider's live-tier hold so zoomed or fitted views sharpen promptly on pointer-up. */
  function commitAdjustments(): void {
    if (!hostViews() || get().batchExporting) return;
    const wasLocal = renderScheduler.localEditActive;
    renderScheduler.clearLocalFull();
    if (!wasLocal) return;
    if (renderScheduler.inFlight) {
      const s = get();
      pendingRelease = { at: performance.now(), session: s.engineSession, decode: s.sidecar.decode };
      return;
    }
    pendingRelease = undefined;
    scheduleFull();
  }

  function scheduleFull(release?: Release) {
    // A local mask edit is a live-tier interaction. Starting the full frame
    // while the user is still dragging makes the next slider step wait for that
    // render; keep full off until the edit window has been quiet for five
    // seconds.
    if (renderScheduler.localEditActive) {
      scheduleLocalFull();
      return;
    }
    renderScheduler.clearFull();
    // An export run renders the frame itself, at the file's own resolution.
    if (get().batchExporting) return;
    const s = get();
    // The final live request is part of the quiet interval after release.
    // Still wait for it to finish before arming the full render.
    const since = release && release.session === s.engineSession && release.decode === s.sidecar.decode &&
      !renderScheduler.decodePending() && !renderScheduler.pairPending() && !renderScheduler.zoomDetailPending() &&
      shouldMapOutputGamut(s, renderProcessVersion(s.sidecar, hostProcessVersions(s)), effectiveNoFilm(s))
      ? release.at : undefined;
    const scheduledAt = since ?? performance.now();
    renderScheduler.scheduleFull((gen) => void renderFull(gen, scheduledAt), renderScheduler.current, since);
  }

  async function renderFull(gen: number, scheduledAt = performance.now()) {
    const s = get();
    const sid = s.engineSession;
    if (syncedGeneration !== gen) return;
    if (!sid || renderScheduler.inFlight || s.redecoding || gen !== renderScheduler.current || (s.tool === 'crop' && geometryInNegative(s.sidecar.params, s.gate, s.sidecar.noFilm))) return;
    const refs = profileRefs(s.sidecar);
    if (s.stalePacks.length || (refs.length && sync.configuredProfileRefKey !== profileRefKey(refs))) return;
    if (detailedGeneration === gen) {
      await refreshThumb();
      if (gen === renderScheduler.current) scheduleLatitudeRefresh();
      return;
    }
    const native = s.nativeSize;
    // A frame no larger than the preview edge is already at its own size.
    if (native && Math.max(native.width, native.height) <= previewEdge()) {
      set({ badge: 'full' });
      await refreshThumb();
      scheduleLatitudeRefresh();
      return;
    }
    renderScheduler.inFlight = true;
    foregroundWork();
    try {
      const t0 = performance.now();
      const r = await renderForView(sid, 'full', gen, scheduledAt);
      if (gen !== renderScheduler.current || get().engineSession !== sid) {
        finishRender(r, 'stale');
        return;
      }
      if (!publishPrint(r, get())) {
        finishRender(r, 'stale');
        if (!renderScheduler.zoomDetailPending()) scheduleFull();
        return;
      }
      const recovered = notePrintCommitted(sid, r);
      platform().log('info', `session: full render ${r.width}x${r.height} landed in ${Math.round(performance.now() - t0)} ms`);
      set({ imageVersion: get().imageVersion + 1, badge: 'full', ...recovered });
      await refreshThumb();
      scheduleLatitudeRefresh();
    } catch (e) {
      if (gen === renderScheduler.current && get().engineSession === sid) noteError(t('session.fullRender'), e, 'full');
    } finally {
      renderScheduler.inFlight = false;
      resumePreviewsWhenIdle();
      if (gen !== renderScheduler.current && get().engineSession && !get().batchExporting) {
        void runPendingPrint();
      }
    }
  }

  return {
    requestPrint, commitAdjustments, scheduleLocalFull, renderFull, discardPendingPreview,
    clearSubjectCache: () => detectedSubjectKeys.clear(),
  };
}
