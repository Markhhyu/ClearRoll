// Canvas.tsx — the picture: WebGL2 draw, fit / 100 % / zoom / pan, the crop
// tool's overlay, the before/after split and the tier badge.
//
// Gestures (Capture One's, as the Mac app has them): wheel zooms about the
// pointer; drag pans with the Hand tool (H), with the middle button, or with
// the Select tool while zoomed in; Space held shows the original. Zoom is in
// *native* pixels per device pixel, so "100 %" is the frame's own pixels
// whatever tier is on the canvas (§7.3: zoom selects no tier).

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import * as ContextMenu from '@radix-ui/react-context-menu';
import { importFolderDialog, openFilesDialog } from '../windows/actions';
import {
  type CropAspect,
  type Geometry,
  type Point,
  CROP_ASPECT_PICKER,
  GEOMETRY_DEFAULT,
  aspectCanonical,
  aspectHasOrientation,
  aspectLabel,
  aspectTransposed,
  cropIsPortrait,
  centre,
  handleAt,
  moved,
  outputPoint,
  outputSize,
  resized,
  sourcePoint,
  type CropHandle,
  handlePosition,
  CROP_HANDLES,
  isCorner,
  rotated,
  straightened,
  straightenAngle,
  withAspect,
  withPickerAspect,
} from '@shared/geometry';
import { clamp } from '@shared/params';
import { detectLevelAngle } from '@shared/autoLevel';
import { canvasGeometryFor, edgeEffective, geometryInNegative, sourceGeometryFor } from '@shared/filmEdge';
import {
  buildInstantCaption, instantCaptionFontCss, instantFrameFamily, instantMtfSigmaPx, instantPaperInk, instantPaperPaint, rgbCss,
} from '@shared/instantFrame';
import { draggedPlacement, pairAspect, pairRects, PAIR_SIDES, PLACEMENT_DEFAULT, zoomedPlacement, type PairPlacement, type PairRect, type PairSide } from '@shared/pair';
import { createCanvasRenderer, type CanvasRenderer } from './renderer';
import type { DrawState } from './glRenderer';
import { draftHighlights, type LinearPreview } from './linearPreview';
import { legacyProcessVersions, renderProcessVersion } from '@shared/sidecar';
import { dodgeBurnCanvasVisible, patchMaskLayer, resolveCanvasMasks } from '../state/masks';
import { useFramePaperStyle } from '../state/borders';
import { frameImages } from '../state/frames';
import { libraryStore } from '../state/library';
import {
  AUTO_LEVEL_LEVEL_DEG,
  beginGesture,
  choosePairHole,
  click,
  commitPairPlacement,
  pairCanvasRects,
  setPairHole,
  setPairLayer,
  setPairPlacement,
  togglePairPlacing,
  noteFitZoom,
  noteCanvasPx,
  noteDisplaySpace,
  noteHdrOutput,
  noteHdrPreview,
  noteTextureLimit,
  notePreviewDrawn,
  linearGradeActive,
  linearViewportRequest,
  registerLinearViewport,
  pickNeutralAt,
  pickLayer2NeutralAt,
  rejectAutoLevel,
  resolveAutoLevel,
  sessionStore,
  applyCrop,
  cancelCrop,
  setComparePosition,
  setAdjustments,
  setFrameInstant,
  setGeometry,
  setOriginal,
  setTool,
  setView,
  useFrameInstant,
  useSession,
  resetCropToOriginal,
} from '../state/session';
import { PillMenu } from '../controls/controls';
import { histogramOf, type Histogram } from './histogram';
import { hasOutputSubscribers, publishHistogram, publishOutput } from './output';
import { useI18n } from '../i18n';
import { useSettings } from '../state/settings';
import { resolveDisplaySpace } from '../image/colorSpace';
import { recordDisplayDraw, watchDisplayProfile } from '../image/displayProfile';
import { onFrameDrop } from '../windows/frameDrag';
import { RadialMaskOverlay } from './RadialMaskOverlay';
import { packPort } from '../ports/packs';
import { LinearMaskOverlay } from './LinearMaskOverlay';
import { MaskCoverageOverlay } from './MaskCoverageOverlay';
import { BrushMaskOverlay } from './BrushMaskOverlay';
import { RetouchOverlay } from './RetouchOverlay';
import { clampZoom } from '@shared/zoom';
import { alignLayoutToTexture, cardStrips, computeLayout, type Layout } from './layout';
import { recordCanvasDraw, recordHistogramSource, recordLinearPreview, recordRenderer } from '../state/telemetry';
import { hostPort } from '../ports/host';
import { platform, type DisplayProfile } from '../platform';
import { resolveCanvasSurround, resolveCanvasSurroundCss } from '@shared/theme';
import type { ReviewLights } from '../state/view';

/** How long a Crop ▸ Auto level request waits for an uncropped print. */
const AUTO_LEVEL_WAIT_MS = 4000;

export function Canvas({ lights = 'on' }: { lights?: ReviewLights } = {}) {
  const { t, t: translate } = useI18n();
  const theme = useSettings((s) => s.theme);
  const canvasSurround = useSettings((s) => s.canvasSurround);
  const normalSurround = resolveCanvasSurround(theme, canvasSurround);
  const surround = lights === 'off' ? 0 : lights === 'dim' ? normalSurround * 0.25 : normalSurround;
  const surroundCss = lights === 'on' ? resolveCanvasSurroundCss(theme, canvasSurround) : `rgb(${surround * 255} ${surround * 255} ${surround * 255})`;
  const clippingWarnings = useSession((s) => s.clippingWarnings);
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const rendererRef = useRef<CanvasRenderer | null>(null);
  const [rendererReady, setRendererReady] = useState(0);
  const hdrDisplay = useSession((s) => s.hdrOutput === 'extended');
  const redrawHdr = useRef<((state: DrawState) => boolean) | null>(null);
  const [displayProfile, setDisplayProfile] = useState<DisplayProfile | null>(null);
  const outputSeq = useRef(0);
  const [size, setSize] = useState({ width: 0, height: 0, dpr: 1 });
  const [glError, setGlError] = useState<string | null>(null);
  const [straightenLine, setStraightenLine] = useState<{ from: Point; to: Point } | null>(null);
  const [pairMenuSide, setPairMenuSide] = useState<PairSide | null>(null);
  const contextSide = useRef<PairSide | null>(null);
  const uploaded = useRef({ print: null as unknown, original: null as unknown });
  const drawState = useRef<DrawState | null>(null);
  const draftForFrame = useRef<unknown>(null);
  const redrawDraft = useRef<((state: DrawState) => boolean) | null>(null);
  /** The last Crop ▸ Auto level request this canvas answered. */
  const autoLevelSeen = useRef(0);
  // Pan fires at pointer rate; the store only needs the latest centre per
  // animation frame, and the flush on pointer-up keeps the final position.
  const panFrame = useRef<number | null>(null);
  const panNext = useRef<{ cx: number; cy: number } | null>(null);

  const imageVersion = useSession((s) => s.imageVersion);
  const geometry = useSession((s) => s.sidecar.geometry);
  const params = useSession((s) => s.sidecar.params);
  const metadata = useSession((s) => s.metadata);
  const catalog = useSession((s) => s.catalog);
  const noFilm = useSession((s) => s.sidecar.noFilm);
  const gate = useSession((s) => s.gate);
  const adjustments = useSession((s) => s.sidecar.adjustments);
  const maskOverlay = useSession((s) => s.maskOverlay && s.hello?.methods?.includes('mask_preview'));
  const selectedMaskId = useSession((s) => s.selectedMaskId);
  const shapeMaskId = useSession((s) => s.shapeMaskId);
  const brushMaskId = useSession((s) => s.brushMaskId);
  // Print-side dodge/burn layers get the same handles and the same O overlay as
  // a local grade — but only where the print stage can actually run (PV2, a host
  // that advertises the capability, and film that is not bypassed).
  const dodgeBrushErase = useSession((s) => s.dodgeBrushErase);
  const dodgeBurnVisible = useSession((s) => dodgeBurnCanvasVisible({
    processVersion: renderProcessVersion(s.sidecar, s.hello?.process_versions ?? legacyProcessVersions),
    viewOptions: s.hello?.view_options,
    noFilm: s.sidecar.noFilm,
  }));
  const {
    shapeMask, shapeTarget, brushMask, brushTarget, overlayMask,
  } = resolveCanvasMasks(adjustments, { shapeMaskId, brushMaskId: brushMaskId ?? null, selectedMaskId }, { dodgeBurnVisible });
  const retouchActive = useSession((s) => s.retouchActive);
  const nativeSize = useSession((s) => s.nativeSize);
  const view = useSession((s) => s.view);
  const tool = useSession((s) => s.tool);
  const autoLevelRequest = useSession((s) => s.autoLevelRequest);
  const autoLevelStatus = useSession((s) => s.autoLevelStatus);
  const comparing = useSession((s) => s.comparing);
  const comparePosition = useSession((s) => s.comparePosition);
  const showingOriginal = useSession((s) => s.showingOriginal);
  const badge = useSession((s) => s.badge);
  const developing = useSession((s) => s.developing);
  const lastError = useSession((s) => s.lastError);
  const histogramVisible = useSettings((s) => s.histogramVisible);
  const { cardVisible: instantCardVisible, captionEnabled, captionText, captionFields,
    development: instantDevelopment, gloss: instantGloss } = useFrameInstant();
  const instantPaper = useSettings((s) => s.instantPaper);
  const frameBorder = useSession((s) => s.sidecar.border);
  const borderPack = useSession((s) => s.sidecar.packs?.border);
  const cardPaper = useFramePaperStyle(frameBorder ?? (borderPack ? undefined : instantPaper), borderPack);
  const developmentRun = useSettings((s) => s.instantDevelopmentRun);
  const handledDevelopmentRun = useRef(developmentRun);
  const [developPreview, setDevelopPreview] = useState(instantDevelopment);
  const developingPlayback = useRef(false);
  const selection = useSession((s) => s.selection);
  const engineSession = useSession((s) => s.engineSession);
  const redecoding = useSession((s) => s.redecoding);
  const batch = useSession((s) => s.batchExporting);
  const proofing = useSession((s) => s.softProof.enabled);
  const exportOpen = useSession((s) => s.exportOpen);
  const displaySpace = useSession((s) => s.displaySpace);
  const maxTextureSize = useSession((s) => s.maxTextureSize);
  const previewGamut = useSettings((s) => s.previewGamut);
  const originalFallback = !frameImages.print && !!frameImages.original;
  const cropping = tool === 'crop' && !originalFallback;
  const pair = useSession((s) => s.pair), pairLayer = useSession((s) => s.pairLayer), pairPlacing = useSession((s) => s.pairPlacing), pairInfo = useSession((s) => s.pairInfo);
  const hdrRequested = useSettings((s) => s.hdrPreview);
  const hdrPreview = hdrRequested && hdrDisplay && !proofing && !batch && !redecoding && !retouchActive &&
    !pair && !exportOpen && view.fit;
  const pairGates = showingOriginal && pair ? pairRects(pair) : pairCanvasRects();
  const effectiveNoFilm = !pair && gate.noFilm && (noFilm || retouchActive);
  const spotPreview = useSession((s) => !!s.retouchDraft.spotPreview);
  const spotFilterId = 'retouch-spots-' + useId();
  const framing = cropping && geometryInNegative(params, gate, effectiveNoFilm);
  const filmCanvas = !originalFallback && !cropping && !showingOriginal && !!sourceGeometryFor(params, geometry, gate, effectiveNoFilm);
  const canvasGeometry = useMemo(
    () => (originalFallback ? GEOMETRY_DEFAULT : filmCanvas ? canvasGeometryFor(params, geometry, gate, effectiveNoFilm) : geometry),
    [originalFallback, filmCanvas, params, geometry, gate, effectiveNoFilm],
  );
  // An instant film is a print on a card: show that card while editing. The
  // export's own switch still decides whether the file carries it; the film
  // bypass, the before/after original, a half-frame pair and Film Edge each
  // show something that is not this card, so they suppress it.
  const instantFamily = instantFrameFamily(params.filmStock);
  const instantCard = instantCardVisible && cardPaper && instantFamily && !effectiveNoFilm && !showingOriginal && !comparing && !originalFallback
    && !batch && !exportOpen && !pair && !edgeEffective(params.filmEdge, gate, effectiveNoFilm)
    ? instantFamily : null;
  const instantCaption = instantCard && captionEnabled
    ? buildInstantCaption({
      date: metadata?.datetime_original,
      film: catalog.stock(params.filmStock)?.name ?? params.filmStock,
      shutterS: metadata?.shutter_s,
      aperture: metadata?.aperture,
      iso: metadata?.iso,
      custom: captionText,
    }, captionFields)
    : '';

  // The slider sets a resting stage; "Develop again" plays it from blank
  // paper. When it finishes, commit the setting only to the originating frame.
  useEffect(() => {
    if (!developingPlayback.current) setDevelopPreview(instantDevelopment);
  }, [instantDevelopment, selection]);
  useEffect(() => {
    if (handledDevelopmentRun.current === developmentRun) return;
    handledDevelopmentRun.current = developmentRun;
    if (!selection) return;
    developingPlayback.current = true;
    const started = performance.now();
    const duration = 4500;
    let raf = 0;
    const tick = (now: number) => {
      const t = Math.min(1, (now - started) / duration);
      setDevelopPreview(t);
      if (t < 1) {
        raf = requestAnimationFrame(tick);
      } else {
        developingPlayback.current = false;
        setFrameInstant({ development: 1 }, selection);
      }
    };
    raf = requestAnimationFrame(tick);
    return () => { cancelAnimationFrame(raf); developingPlayback.current = false; };
  }, [developmentRun, instantDevelopment, selection]);

  useEffect(() => {
    const c = canvas.current;
    if (!c) return;
    let cancelled = false;
    let instance: CanvasRenderer | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let recoveryAttempts = 0;
    const MAX_RECOVERY_ATTEMPTS = 3;

    const clearUploaded = () => {
      uploaded.current = { print: null, original: null };
    };

    const initRenderer = () => {
      void createCanvasRenderer(c, {
        onLost: (reason) => {
          if (cancelled) return;
          clearUploaded();
          noteHdrOutput('unknown');
          noteHdrPreview(false);
          platform().log('warn', `canvas: renderer context lost (${reason})`);
          if (instance?.backend === 'webgpu') {
            const lost = instance;
            instance = null;
            if (rendererRef.current === lost) rendererRef.current = null;
            try {
              lost.destroy();
            } catch {
              /* already lost */
            }
            if (recoveryAttempts < MAX_RECOVERY_ATTEMPTS) {
              const delayMs = 250 * 2 ** recoveryAttempts;
              recoveryAttempts += 1;
              platform().log('info', `canvas: scheduling WebGPU rebuild #${recoveryAttempts} in ${delayMs} ms`);
              retryTimer = setTimeout(() => {
                retryTimer = null;
                if (!cancelled) initRenderer();
              }, delayMs);
            } else {
              setGlError(`GPU context lost: ${reason}`);
            }
          }
        },
        onRestored: () => {
          if (cancelled) return;
          recoveryAttempts = 0;
          clearUploaded();
          setGlError(null);
          platform().log('info', 'canvas: WebGL2 context restored; re-uploading frame');
          setRendererReady((v) => v + 1);
        },
      }).then(
        (r) => {
          if (cancelled) {
            r.destroy();
            return;
          }
          instance = r;
          rendererRef.current = r;
          clearUploaded();
          setGlError(null);
          noteTextureLimit(r.maxTexture);
          recordRenderer({ backend: r.backend, displayPrecision: r.displayPrecision, hdrMode: r.hdrMode, maxTexture: r.maxTexture });
          platform().log('info', `canvas: renderer ready (${r.backend}, precision=${r.displayPrecision}, hdr=${r.hdrMode}, maxTexture=${r.maxTexture})`);
          setRendererReady((v) => v + 1);
        },
        (e: unknown) => {
          const message = e instanceof Error ? e.message : String(e);
          platform().log('error', `canvas: renderer init failed: ${message}`);
          if (!cancelled) setGlError(message);
        },
      );
    };

    // StrictMode can remount this canvas before the first adapter resolves.
    // A stale renderer would then unconfigure the new renderer's context.
    queueMicrotask(() => { if (!cancelled) initRenderer(); });
    return () => {
      cancelled = true;
      if (retryTimer !== null) clearTimeout(retryTimer);
      noteHdrOutput('unknown');
      noteHdrPreview(false);
      if (instance) {
        instance.destroy();
        if (rendererRef.current === instance) rendererRef.current = null;
      }
    };
  }, []);

  // The browser owns the final monitor ICC conversion. Re-evaluate when the
  // window moves between displays; a requested P3 mode is used only when the
  // actual drawing buffer accepts it. Auto also requires a wide display.
  useEffect(() => {
    const renderer = rendererRef.current;
    if (!renderer) return;
    const gamut = window.matchMedia('(color-gamut: p3)');
    const hdr = window.matchMedia('(dynamic-range: high)');
    const p3 = renderer.supportsP3();
    const readProfile = platform().displayProfile;
    const profile = readProfile && watchDisplayProfile(readProfile, setDisplayProfile);
    const refresh = () => {
      renderer.setHdr(hdr.matches);
      noteDisplaySpace(renderer.setDisplaySpace(resolveDisplaySpace(previewGamut, p3, gamut.matches)));
      if (import.meta.env.VITE_CLEARROLL_HDR_PREVIEW === '1') {
        const extended = renderer.hdrMode === 'extended' && renderer.displayPrecision === 'float16';
        noteHdrOutput(extended ? 'extended' : hdr.matches ? 'standardCanvas' : 'sdr');
      }
      recordRenderer({
        backend: renderer.backend,
        displayPrecision: renderer.displayPrecision,
        hdrMode: renderer.hdrMode,
        maxTexture: renderer.maxTexture,
      });
      const rect = wrap.current?.getBoundingClientRect();
      if (rect) setSize((old) => {
        const dpr = window.devicePixelRatio || 1;
        return old.width === rect.width && old.height === rect.height && old.dpr === dpr ? old
          : { width: rect.width, height: rect.height, dpr };
      });
      profile?.refresh();
    };
    refresh();
    gamut.addEventListener('change', refresh);
    hdr.addEventListener('change', refresh);
    window.addEventListener('focus', refresh);
    window.addEventListener('resize', refresh);
    const unlistenDisplay = platform().onDisplayChange?.(refresh);
    return () => {
      profile?.stop();
      gamut.removeEventListener('change', refresh);
      hdr.removeEventListener('change', refresh);
      window.removeEventListener('focus', refresh);
      window.removeEventListener('resize', refresh);
      unlistenDisplay?.();
    };
  }, [previewGamut, rendererReady]);

  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      const r = el.getBoundingClientRect();
      setSize({ width: r.width, height: r.height, dpr: window.devicePixelRatio || 1 });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const printFrame = frameImages.print;
  const originalFrame = frameImages.original;
  const native = useMemo(() => {
    if (originalFallback && originalFrame) {
      return originalFrame.nativeSize ?? { width: originalFrame.width, height: originalFrame.height };
    }
    return (filmCanvas ? printFrame?.nativeSize : nativeSize)
      ?? (printFrame ? { width: printFrame.width, height: printFrame.height } : null);
  }, [originalFallback, originalFrame, filmCanvas, printFrame, nativeSize]);

  const layout = useMemo(() => {
    if (!native || size.width <= 0) return null;
    const measuredLayout = computeLayout(
      { width: Math.round(size.width * size.dpr), height: Math.round(size.height * size.dpr) },
      native,
      canvasGeometry,
      cropping,
      view,
      cropping ? 24 * size.dpr : 0,
      instantCard,
      cardPaper,
    );
    return !cropping && !originalFallback && !framing && !comparing && !showingOriginal
      ? alignLayoutToTexture(measuredLayout, printFrame)
      : measuredLayout;
  }, [
    native,
    size.width,
    size.height,
    size.dpr,
    canvasGeometry,
    cropping,
    view,
    instantCard,
    cardPaper,
    originalFallback,
    framing,
    comparing,
    showingOriginal,
    printFrame,
  ]);
  // The host applies the 7-10 lp/mm print MTF to the proof/export. The canvas
  // is a GL texture scaled by the view, so the same physical sigma becomes a
  // CSS blur at the displayed picture scale. It is an approximation of the
  // pixel pass, but the same frequency and the same family.
  const mtfBlurCss = instantCard && native && layout
    ? instantMtfSigmaPx(instantCard, layout.out.width, layout.out.height) *
      (layout.outSize.width / Math.max(1, layout.out.width)) / size.dpr
    : 0;
  const cropGateHeld = edgeEffective(params.filmEdge, gate, effectiveNoFilm);
  const cropSize = nativeSize ?? layout?.native ?? { width: 3000, height: 2000 };
  const cropPortrait = cropIsPortrait(geometry, cropSize);
  const cropAspectFallback = cropGateHeld
    ? translate('canvas.filmFormat')
    : geometry.lockedRatio != null
      ? translate('canvas.fixedRatio')
      : translate('canvas.currentRatio');
  const layoutFitZoom = layout?.fitZoom ?? null;
  const layoutViewportWidth = layout?.viewport.width ?? 0;
  const layoutViewportHeight = layout?.viewport.height ?? 0;
  useEffect(() => {
    if (layoutFitZoom !== null) {
      noteFitZoom(layoutFitZoom);
      noteCanvasPx(layoutViewportWidth, layoutViewportHeight);
    }
  }, [layoutFitZoom, layoutViewportWidth, layoutViewportHeight]);

  // The frame's textures, uploaded once per image. Both the draw and the
  // output (navigator, histogram) need them; the output must not depend on the
  // draw having run first, which it has not while the canvas is unmeasured --
  // a histogram computed from no image then never came back.
  const ensureUploaded = (r: CanvasRenderer) => {
    if (uploaded.current.print !== frameImages.print) {
      r.setImage(frameImages.print);
      uploaded.current.print = frameImages.print;
    }
    if (uploaded.current.original !== frameImages.original) {
      r.setOriginal(frameImages.original);
      uploaded.current.original = frameImages.original;
    }
  };

  // Draw.
  useEffect(() => {
    const r = rendererRef.current;
    const c = canvas.current;
    if (!r || !c || size.width === 0) return;
    const vw = Math.round(size.width * size.dpr);
    const vh = Math.round(size.height * size.dpr);
    if (c.width !== vw || c.height !== vh) {
      c.width = vw;
      c.height = vh;
    }
    ensureUploaded(r);
    if (!layout) {
      drawState.current = null;
      r.clear(vw, vh, surround);
      noteHdrPreview(false);
      return;
    }
    const state: DrawState = {
      viewport: layout.viewport,
      offset: layout.offset,
      outSize: layout.outSize,
      display: layout.display,
      editingCrop: cropping ? geometry : null,
      sourceSize: layout.native,
      adjustments,
      compare: originalFallback || framing || showingOriginal ? 2 : comparing ? 1 : 0,
      split: comparePosition,
      surround,
      clippingWarnings,
    };
    const previous = drawState.current;
    drawState.current = state;
    if (draftForFrame.current && draftForFrame.current === frameImages.print && state.compare === 0 && !cropping) {
      const reviewChanged = previous?.surround !== state.surround || previous?.clippingWarnings !== state.clippingWarnings;
      if (!reviewChanged) return;
      if (redrawDraft.current?.(state)) {
        recordCanvasDraw();
        return;
      }
    }
    draftForFrame.current = null;
    if (hdrPreview && redrawHdr.current?.(state)) {
      recordCanvasDraw();
      return;
    }
    r.draw(state);
    noteHdrPreview(false);
    recordDisplayDraw(displayProfile);
    recordCanvasDraw();
    notePreviewDrawn(state.compare !== 2);
  }, [rendererReady, hdrPreview, imageVersion, displaySpace, displayProfile, surround, clippingWarnings, size, geometry, adjustments, cropping, framing, comparing, comparePosition, showingOriginal, originalFallback, layout]);

  useEffect(() => {
    const renderer = rendererRef.current;
    const request = linearViewportRequest();
    const host = hostPort();
    if (!renderer?.prepareLinearPreview || !renderer.drawLinearPreview || !request || !host.prepareLinearPreview) return;
    let cancelled = false;
    let draft: LinearPreview | undefined;
    let unregister: (() => void) | undefined;
    const current = () => !cancelled && rendererRef.current === renderer && request.current();
    // Let the normal first-frame and quiet-window full render settle before
    // reserving WebGPU buffers for an interactive edit.
    const timer = setTimeout(() => {
      if (!current()) return;
      void host.prepareLinearPreview!(request.session, request.options, current).then(async (input) => {
        if (!current()) return;
        const pin = request.options.adjustments.lookLut;
        const table = pin ? await packPort().lut(pin) : undefined;
        if (!current()) return;
        const prepared = await renderer.prepareLinearPreview!(input, table, hdrPreview);
        if (!current()) {
          prepared.destroy();
          return;
        }
        draft = prepared;
        recordLinearPreview({
          width: prepared.texture.width, height: prepared.texture.height,
          bytes: prepared.allocatedBytes, extended: prepared.extended,
        });
        const drawPreview = (state: DrawState, grade: typeof request.options.adjustments) => {
          if (!current() || !renderer.drawLinearPreview!(state, prepared, grade, request.options.geometry)) return false;
          noteHdrPreview(prepared.extended);
          return true;
        };
        if (prepared.extended) {
          // Only replace the settled fit view while its exact host request is
          // current. Drag updates below continue to use the same resident GPU data.
          redrawHdr.current = (state) => drawPreview(state, request.options.adjustments);
          if (drawState.current && redrawHdr.current(drawState.current)) recordCanvasDraw();
        }
        unregister = registerLinearViewport(request, (grade, inputAt) => {
          const state = drawState.current;
          if (!state || state.compare !== 0 || !drawPreview(state, grade)) return false;
          draftForFrame.current = frameImages.print;
          redrawDraft.current = (next) => drawPreview(next, grade);
          recordCanvasDraw();
          recordLinearPreview({ inputAt });
          return true;
        }, async () => ({
          width: prepared.texture.width, height: prepared.texture.height, format: 'rgba16',
          colorSpace: prepared.display, data: await prepared.readPixels(),
        }), prepared.extended ? async () => draftHighlights(await prepared.readPixels()) : undefined);
      }).catch((error: unknown) => {
        if (current()) platform().log('warn', `Linear preview unavailable: ${String(error)}`);
      });
    }, 450);
    return () => {
      cancelled = true;
      clearTimeout(timer);
      unregister?.();
      if (draft?.extended) {
        noteHdrPreview(false);
        redrawHdr.current = null;
        draftForFrame.current = null;
      }
      if (draft) redrawDraft.current = null;
      draft?.destroy();
      if (draft) recordLinearPreview(null);
    };
  }, [rendererReady, hdrPreview, imageVersion, engineSession, displaySpace, comparing, showingOriginal, cropping, exportOpen, view.fit]);

  // The output, small: navigator and histogram (the canvas's frame, trap 33).
  useEffect(() => {
    const r = rendererRef.current;
    if (!r || !native || (!frameImages.print && !originalFallback)) {
      publishOutput(null);
      publishHistogram(null);
      return;
    }
    let cancelled = false;
    const t = setTimeout(() => {
      if (cancelled || rendererRef.current !== r || linearGradeActive()) return;
      const wantPixels = exportOpen || hasOutputSubscribers();
      if (!wantPixels && !histogramVisible) {
        publishOutput(null);
        publishHistogram(null);
        return;
      }
      const outputGeometry = framing ? geometry : canvasGeometry;
      const out = outputSize(outputGeometry, native);
      // Small for the navigator and the histogram; larger while the export
      // page shows it as the proof.
      const k = (exportOpen ? 1400 : 256) / Math.max(out.width, out.height);
      const w = Math.max(1, Math.round(out.width * k));
      const h = Math.max(1, Math.round(out.height * k));
      const state: DrawState = {
        viewport: { width: w, height: h },
        offset: { x: 0, y: 0 },
        outSize: { width: w, height: h },
        display: outputGeometry,
        editingCrop: null,
        sourceSize: native,
        adjustments,
        compare: originalFallback || framing ? 2 : 0,
        split: 0.5,
        surround,
      };
      ensureUploaded(r);
      const seq = ++outputSeq.current;
      const finishPixels = (px: Uint8Array | null, precomputedHist: Histogram | null) => {
        if (cancelled || outputSeq.current !== seq || rendererRef.current !== r) return;
        publishOutput(wantPixels && px ? { width: w, height: h, data: px, colorSpace: r.displaySpace } : null);
        if (precomputedHist) {
          recordHistogramSource(true);
          publishHistogram(precomputedHist);
        } else if (px) {
          recordHistogramSource(false);
          void histogramOf(px).then((hist) => {
            if (!cancelled && outputSeq.current === seq) {
              publishHistogram(hist);
            }
          });
        } else {
          publishHistogram(null);
        }
        // `renderOutput` in WebGL2 leaves its internal FBO state; redraw canvas viewport.
        if (r.backend === 'webgl2' && drawState.current) r.draw(drawState.current);
      };
      if (r.renderOutputWithHistogram) {
        void r.renderOutputWithHistogram(state, w, h, wantPixels).then((res) => finishPixels(res.pixels, res.histogram));
      } else {
        void Promise.resolve(r.renderOutput(state, w, h)).then((px) => finishPixels(px, null));
      }
    }, 60);
    return () => { cancelled = true; clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rendererReady, imageVersion, displaySpace, geometry, adjustments, native?.width, native?.height, exportOpen, framing, filmCanvas, histogramVisible]);

  // ---- auto level (Crop ▸ Auto level)
  //
  // The crop tool renders the *uncropped* frame (session.ts passes
  // GEOMETRY_DEFAULT to render_view while `tool === 'crop'`), which is the
  // picture the detector needs. Until that image lands the canvas may still
  // hold the previous, cropped or rotated print: wait for imageVersion and
  // measure again rather than measure the wrong frame.
  useEffect(() => {
    if (autoLevelStatus.phase !== 'pending' || autoLevelRequest !== autoLevelStatus.request) return;
    if (autoLevelSeen.current >= autoLevelRequest) return;
    if (tool !== 'crop' || originalFallback || framing || !nativeSize) return;
    const image = frameImages.print;
    if (!image || image.width <= 0 || image.height <= 0 || !image.data.length) return;
    const processed = image.processedGeometry;
    const uncropped = !processed
      || (processed.crop.x === 0 && processed.crop.y === 0 && processed.crop.width === 1 && processed.crop.height === 1
        && processed.angle === 0 && ((processed.quarterTurns % 4) + 4) % 4 === 0 && !processed.flipH && !processed.flipV);
    const nativeAspect = nativeSize.width / Math.max(nativeSize.height, 1);
    const sameFrame = Math.abs(image.width / Math.max(image.height, 1) - nativeAspect) <= nativeAspect * 0.01 + 1e-6;
    if (!uncropped || !sameFrame) return;
    autoLevelSeen.current = autoLevelRequest;
    let result: ReturnType<typeof detectLevelAngle>;
    try {
      result = detectLevelAngle({ width: image.width, height: image.height, data: image.data, format: image.format });
    } catch {
      result = null;
    }
    if (!result) {
      rejectAutoLevel('no-lines');
      return;
    }
    const { angle, confidence, kind } = result;
    // A hair off level is left alone: straightening it only shrinks the crop.
    if (Math.abs(angle) >= AUTO_LEVEL_LEVEL_DEG) {
      beginGesture();
      setGeometry((q) => straightened(q, angle, nativeSize), { coalesce: true });
    }
    resolveAutoLevel(angle, confidence, kind);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoLevelRequest, autoLevelStatus, imageVersion, tool, originalFallback, framing, nativeSize?.width, nativeSize?.height]);

  // A frame that never becomes measurable still answers the request, so the
  // caption does not sit on "finding…" forever.
  useEffect(() => {
    if (autoLevelStatus.phase !== 'pending') return;
    const timer = setTimeout(() => {
      autoLevelSeen.current = Math.max(autoLevelSeen.current, autoLevelStatus.request);
      rejectAutoLevel('no-frame');
    }, AUTO_LEVEL_WAIT_MS);
    return () => clearTimeout(timer);
  }, [autoLevelStatus]);

  // Leaving the crop tool answers a pending request rather than measuring a
  // frame the tool no longer shows.
  useEffect(() => {
    if (autoLevelStatus.phase === 'pending' && tool !== 'crop') rejectAutoLevel('cancelled');
  }, [autoLevelStatus, tool]);

  // ---- pointer
  const drag = useRef<
    | null
    | { kind: 'pan'; x: number; y: number; cx: number; cy: number }
    | { kind: 'crop'; handle: CropHandle; start: Point; g: Geometry }
    | { kind: 'straighten'; start: Point; g: Geometry }
    | { kind: 'pair'; start: Point; side: PairSide; placement: PairPlacement; source: { width: number; height: number }; rect: PairRect }
    | { kind: 'split' }
  >(null);
  useEffect(() => { drag.current = null; setStraightenLine(null); setPairMenuSide(null); }, [tool, selection]);

  const toSource = useCallback(
    (clientX: number, clientY: number): Point | null => {
      if (!layout || !wrap.current) return null;
      const rect = wrap.current.getBoundingClientRect();
      const px = (clientX - rect.left) * size.dpr;
      const py = (clientY - rect.top) * size.dpr;
      const ouv = { x: (px - layout.offset.x) / layout.outSize.width, y: (py - layout.offset.y) / layout.outSize.height };
      return sourcePoint(layout.display, ouv, layout.native);
    },
    [layout, size.dpr],
  );

  const pairSideAt = (x: number, y: number): PairSide | null => {
    if (!pairGates) return null;
    const point = toSource(x, y);
    if (!point) return null;
    return PAIR_SIDES.find((side) => {
      const gate = pairGates[side];
      return point.x >= gate.x && point.x <= gate.x + gate.width && point.y >= gate.y && point.y <= gate.y + gate.height;
    }) ?? null;
  };

  useEffect(() => wrap.current ? onFrameDrop(wrap.current, ({ path, clientX, clientY }) => {
    if (!pair || !pairGates || !path || batch) return false;
    const point = toSource(clientX, clientY);
    const side = point && PAIR_SIDES.find((s) => { const r = pairGates[s]; return point.x >= r.x && point.y >= r.y && point.x <= r.x + r.width && point.y <= r.y + r.height; });
    if (!side) return false;
    void setPairHole(side, path);
    return true;
  }) : undefined, [pair, pairGates, batch, toSource]);

  const onPointerDown = (e: React.PointerEvent) => {
    if (!layout || batch) return;
    setPairMenuSide(null);
    if (e.button === 2) return;
    if (e.pointerType !== 'mouse') contextSide.current = pairSideAt(e.clientX, e.clientY);
    if (tool === 'neutral' && e.button === 0) {
      const p = toSource(e.clientX, e.clientY);
      if (p && p.x >= 0 && p.x <= 1 && p.y >= 0 && p.y <= 1) void pickNeutralAt(p.x, p.y);
      return;
    }
    // Layer 2's picker samples the print, so its coordinates come from the
    // same source surrogate as the RAW one — crop and turns included.
    if (tool === 'layer2-neutral' && e.button === 0) {
      const p = toSource(e.clientX, e.clientY);
      if (p && p.x >= 0 && p.x <= 1 && p.y >= 0 && p.y <= 1) void pickLayer2NeutralAt(p.x, p.y);
      return;
    }
    (e.target as Element).setPointerCapture?.(e.pointerId);
    if (pair && pairGates && e.button === 0 && tool === 'select') {
      const point = toSource(e.clientX, e.clientY);
      const hit = point && PAIR_SIDES.find((side) => { const r = pairGates[side]; return point.x >= r.x && point.y >= r.y && point.x <= r.x + r.width && point.y <= r.y + r.height; });
      if (!hit) setPairLayer('film');
      else {
        const hole = pair[hit], info = pairInfo?.[hit];
        if (pairPlacing && pairLayer === hit && hole && info?.available) {
          beginGesture(); drag.current = { kind: 'pair', start: point!, side: hit, placement: hole.placement, source: outputSize(hole.geometry, info), rect: pairGates[hit] }; return;
        }
        setPairLayer(hit);
        if (!hole) { void choosePairHole(hit); return; }
      }
    }
    if (cropping && e.button === 0) {
      const s = toSource(e.clientX, e.clientY);
      if (!s) return;
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        drag.current = { kind: 'straighten', start: s, g: geometry };
        setStraightenLine({ from: s, to: s });
        return;
      }
      const tol = (12 * size.dpr) / layout.zoom;
      const h = handleAt(geometry, s, layout.native, tol);
      if (h) {
        beginGesture();
        drag.current = { kind: 'crop', handle: h, start: s, g: geometry };
      }
      return;
    }
    const zoomedIn = layout.outSize.width > layout.viewport.width + 1 || layout.outSize.height > layout.viewport.height + 1;
    if (e.button === 1 || tool === 'hand' || (tool === 'select' && zoomedIn)) {
      const s = sessionStore.getState().view;
      const cx = s.fit ? 0.5 : s.cx;
      const cy = s.fit ? 0.5 : s.cy;
      if (s.fit) setView({ fit: false, zoom: layout.zoom, cx, cy });
      drag.current = { kind: 'pan', x: e.clientX, y: e.clientY, cx, cy };
    }
  };

  const queuePan = (cx: number, cy: number) => {
    panNext.current = { cx, cy };
    if (panFrame.current !== null) return;
    panFrame.current = requestAnimationFrame(() => {
      panFrame.current = null;
      const next = panNext.current;
      panNext.current = null;
      if (next) setView(next);
    });
  };

  const flushPan = () => {
    if (panFrame.current !== null) {
      cancelAnimationFrame(panFrame.current);
      panFrame.current = null;
    }
    const next = panNext.current;
    panNext.current = null;
    if (next) setView(next);
  };

  useEffect(() => () => {
    if (panFrame.current !== null) cancelAnimationFrame(panFrame.current);
  }, []);

  const onPointerMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d || !layout) return;
    if (d.kind === 'pair') {
      const point = toSource(e.clientX, e.clientY);
      if (point && pair) setPairPlacement(d.side, () => draggedPlacement(d.placement,
        { x: (point.x - d.start.x) / d.rect.width, y: (point.y - d.start.y) / d.rect.height }, d.source, pairAspect(pair)), true, true);
    } else if (d.kind === 'pan') {
      const dx = ((e.clientX - d.x) * size.dpr) / layout.outSize.width;
      const dy = ((e.clientY - d.y) * size.dpr) / layout.outSize.height;
      queuePan(clamp(d.cx - dx, 0, 1), clamp(d.cy - dy, 0, 1));
    } else if (d.kind === 'straighten') {
      const to = toSource(e.clientX, e.clientY);
      if (to) setStraightenLine({ from: d.start, to });
    } else if (d.kind === 'crop') {
      const s = toSource(e.clientX, e.clientY);
      if (!s) return;
      if (d.handle === 'body') {
        setGeometry(() => moved(d.g, { x: s.x - d.start.x, y: s.y - d.start.y }, layout.native), { coalesce: true });
      } else {
        setGeometry(() => resized(d.g, d.handle, s, layout.native), { coalesce: true });
      }
    } else if (d.kind === 'split' && wrap.current) {
      const rect = wrap.current.getBoundingClientRect();
      const px = (e.clientX - rect.left) * size.dpr;
      setComparePosition((px - layout.offset.x) / layout.outSize.width);
    }
  };

  const onPointerUp = (e: React.PointerEvent) => {
    const d = drag.current;
    if (d?.kind === 'pan') flushPan();
    if (d?.kind === 'pair') commitPairPlacement();
    if (d?.kind === 'straighten' && layout) {
      const to = toSource(e.clientX, e.clientY);
      // This crop view displays the unrotated source with a rotated crop
      // overlay. Source-space endpoints solve an absolute angle; adding the
      // old angle (as in Mac's rotating edit-space view) would double it.
      const angle = to ? straightenAngle(d.start, to, layout.native) : null;
      if (angle !== null) {
        beginGesture();
        setGeometry(() => straightened(d.g, angle, layout.native), { coalesce: true });
      }
    }
    drag.current = null;
    setStraightenLine(null);
  };

  const onWheel = (e: React.WheelEvent) => {
    if (!layout || cropping || !wrap.current) return;
    if (pair && pairPlacing && pairLayer !== 'film' && pairGates) {
      const hole = pair[pairLayer], info = pairInfo?.[pairLayer], point = toSource(e.clientX, e.clientY), r = pairGates[pairLayer];
      if (hole && info?.available) setPairPlacement(pairLayer, (p) => zoomedPlacement(p, Math.exp(-e.deltaY * (e.ctrlKey ? .01 : .0015)),
        point && point.x >= r.x && point.x <= r.x + r.width && point.y >= r.y && point.y <= r.y + r.height
          ? { x: (point.x - r.x) / r.width, y: (point.y - r.y) / r.height } : { x: .5, y: .5 }, outputSize(hole.geometry, info), pairAspect(pair)));
      return;
    }
    const rect = wrap.current.getBoundingClientRect();
    const px = (e.clientX - rect.left) * size.dpr;
    const py = (e.clientY - rect.top) * size.dpr;
    const ou = { x: (px - layout.offset.x) / layout.outSize.width, y: (py - layout.offset.y) / layout.outSize.height };
    const factor = Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015));
    const zoom = clampZoom(layout.zoom * factor, layout.fitZoom);
    const outW = layout.out.width * zoom;
    const outH = layout.out.height * zoom;
    // Keep the output point under the pointer where it is.
    const cx = clamp(ou.x - (px - layout.viewport.width / 2) / outW, 0, 1);
    const cy = clamp(ou.y - (py - layout.viewport.height / 2) / outH, 0, 1);
    setView({ fit: false, zoom, cx, cy }, { deferDetail: true });
  };

  // Space held: the original (one draw).
  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      const s = sessionStore.getState();
      if (
        e.code === 'Space' &&
        !e.repeat &&
        !libraryStore.getState().open &&
        !s.exportOpen &&
        !s.settingsOpen &&
        !s.aboutOpen &&
        !s.shortcutsOpen &&
        !s.historyOpen &&
        !isTyping(e.target)
      ) {
        e.preventDefault();
        setOriginal(true);
      }
    };
    const up = (e: KeyboardEvent) => {
      if (e.code === 'Space') setOriginal(false);
    };
    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    return () => {
      window.removeEventListener('keydown', down);
      window.removeEventListener('keyup', up);
    };
  }, []);

  const cursor = cropping || tool === 'neutral' || tool === 'layer2-neutral' ? 'crosshair' : tool === 'hand' || pairPlacing ? 'grab' : 'default';
  const css = (v: number) => v / size.dpr;
  const maskViewport = layout ? { left: css(layout.offset.x), top: css(layout.offset.y), width: css(layout.outSize.width), height: css(layout.outSize.height) } : null;
  const textureLimited = maxTextureSize !== null && layout && !view.fit && !cropping && view.zoom >= 1
    && Math.max(layout.out.width, layout.out.height) > maxTextureSize;

  const showSpots = spotPreview && retouchActive && !pair && !originalFallback && !showingOriginal && !comparing
    && !batch && !exportOpen && tool === 'select';
  const previewBlur = mtfBlurCss > 0.01 ? 'blur(' + mtfBlurCss.toFixed(3) + 'px)' : '';
  const previewFilter = [previewBlur, showSpots ? 'url(#' + spotFilterId + ')' : ''].filter(Boolean).join(' ');

  const picture = (
    <div
      ref={wrap}
      className="canvas-wrap"
      data-canvas-surround={canvasSurround}
      style={{ cursor, backgroundColor: surroundCss }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={() => { drag.current = null; setStraightenLine(null); }}
      onWheel={onWheel}
      onDoubleClick={(e) => {
        // Crop's way out: a double-click on the picture. Outside the crop tool
        // the gesture is left alone (fit / 100 % keep their own handlers).
        if (!cropping) return;
        e.preventDefault();
        setTool('select');
      }}
      data-testid="canvas"
    >
      {showSpots && (
        <svg aria-hidden="true" width="0" height="0" style={{ position: 'absolute' }}>
          <defs>
            <filter id={spotFilterId} colorInterpolationFilters="sRGB">
              <feColorMatrix type="saturate" values="0" result="gray" />
              <feGaussianBlur in="gray" stdDeviation="4" edgeMode="duplicate" result="smooth" />
              <feBlend in="gray" in2="smooth" mode="difference" />
              <feComponentTransfer>
                <feFuncR type="linear" slope="6" intercept="0.1" />
                <feFuncG type="linear" slope="6" intercept="0.1" />
                <feFuncB type="linear" slope="6" intercept="0.1" />
              </feComponentTransfer>
              <feComposite in2="SourceAlpha" operator="in" />
            </filter>
          </defs>
        </svg>
      )}
      <canvas
        ref={canvas}
        className="canvas-gl"
        style={previewFilter ? { filter: previewFilter } : undefined}
      />
      {layout?.card && (() => {
        const card = layout.card;
        const image = { x: layout.offset.x, y: layout.offset.y, width: layout.outSize.width, height: layout.outSize.height };
        const radius = Math.min(card.width, card.height) * 0.03;
        return (
          <div data-testid="instant-card" aria-hidden="true"
            style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
            <div data-testid="instant-card-paper" style={{
              position: 'absolute', left: css(card.x), top: css(card.y),
              width: css(card.width), height: css(card.height),
              borderRadius: css(radius), overflow: 'hidden',
              boxShadow: '0 14px 36px rgba(0, 0, 0, 0.30), 0 2px 6px rgba(0, 0, 0, 0.22)',
            }}>
              {cardStrips(card, image).map((s) => {
                const paint = instantPaperPaint(card.style, card.family, {
                  // The layout is in device pixels; CSS backgrounds are laid out
                  // in CSS pixels, so a 150 % display would otherwise scale the
                  // paper pattern by 1.5 as well.
                  width: css(card.width), height: css(card.height),
                  offsetX: css(s.x - card.x), offsetY: css(s.y - card.y),
                });
                return (
                  <div key={s.key} style={{
                    position: 'absolute', left: css(s.x - card.x), top: css(s.y - card.y),
                    width: css(s.width), height: css(s.height), ...paint,
                  }} className="instant-paper-strip" />
                );
              })}
            </div>
            {developPreview < 0.999 && (
              <div data-testid="instant-development" style={{
                position: 'absolute', left: css(image.x), top: css(image.y),
                width: css(image.width), height: css(image.height),
                background: card.paper, opacity: 1 - developPreview,
              }} />
            )}
            <div data-testid="instant-card-edge" style={{
              position: 'absolute', left: css(image.x), top: css(image.y),
              width: css(image.width), height: css(image.height),
              boxShadow: 'inset 0 0 0 1px rgba(0, 0, 0, 0.10)',
            }} />
            {instantCaption && (() => {
              const foot = cardStrips(card, image).find((s) => s.key === 'bottom');
              if (!foot) return null;
              const lines = instantCaption.split('\n').length;
              const longest = Math.max(...instantCaption.split('\n').map((line) => line.length));
              const fit = Math.min(1, 26 / Math.max(26, longest));
              return (
                <div data-testid="instant-caption" style={{
                  position: 'absolute', left: css(foot.x), top: css(foot.y),
                  width: css(foot.width), height: css(foot.height),
                  display: 'flex', alignItems: 'center', justifyContent: 'center', textAlign: 'center',
                  fontFamily: instantCaptionFontCss(instantCaption),
                  fontSize: Math.max(9, css(foot.height) * (lines > 1 ? 0.24 : 0.30) * fit),
                  lineHeight: 1.02, color: rgbCss(instantPaperInk(card.style, card.family)), whiteSpace: 'pre',
                  transform: 'rotate(-1.1deg)', overflow: 'hidden',
                }}>{instantCaption}</div>
              );
            })()}
            {instantGloss > 0.001 && (
              <div data-testid="instant-gloss" style={{
                position: 'absolute', left: css(card.x), top: css(card.y),
                width: css(card.width), height: css(card.height),
                opacity: instantGloss, mixBlendMode: 'screen',
                borderRadius: css(radius),
                background: 'linear-gradient(118deg, rgba(255,255,255,0.30) 0%, rgba(255,255,255,0.05) 30%, rgba(255,255,255,0) 52%, rgba(255,255,255,0.08) 76%, rgba(255,255,255,0.22) 100%)',
              }} />
            )}
          </div>
        );
      })()}
      {maskOverlay && overlayMask && layout && maskViewport && engineSession && frameImages.print && !redecoding
        && !showingOriginal && !comparing && !batch && !exportOpen && !retouchActive && !pairPlacing
        && (tool === 'select' || tool === 'hand') && (!pair || pairLayer === 'film') && (
          <MaskCoverageOverlay key={`${engineSession}/${overlayMask.id}`} session={engineSession} layer={overlayMask}
            {...maskViewport} frameWidth={layout.out.width} frameHeight={layout.out.height} />
        )}
      {maskViewport && shapeMask && selection && engineSession && !originalFallback && !showingOriginal && !comparing && !batch && !exportOpen
        && tool === 'select' && (!pair || pairLayer === 'film') && (shapeMask.kind === 'linear'
          ? <LinearMaskOverlay key={selection + shapeMask.id} layer={shapeMask} {...maskViewport} onCommit={(gradient) => {
            beginGesture();
            setAdjustments((a) => patchMaskLayer(a, shapeTarget, shapeMask.id, gradient), { coalesce: true });
          }} />
          : <RadialMaskOverlay key={selection + shapeMask.id} layer={shapeMask} target={shapeTarget} {...maskViewport} />
        )}
      {maskViewport && brushMask && selection && engineSession && !originalFallback && !showingOriginal && !comparing && !batch && !exportOpen
        && tool === 'select' && (!pair || pairLayer === 'film') && (
          <BrushMaskOverlay key={selection + brushMask.id} layer={brushMask} target={brushTarget} {...maskViewport}
            // A dodge/burn layer stores no brush mode; the panel's Add/Subtract lives in the session.
            {...(brushTarget === 'dodgeBurn' ? { erase: dodgeBrushErase } : {})}
            viewportWidth={size.width} viewportHeight={size.height} />
        )}
      {layout && retouchActive && !pair && selection && engineSession && !originalFallback && !showingOriginal && !comparing && !batch && !exportOpen
        && tool === 'select' && (
          <RetouchOverlay
            key={selection + '-retouch'}
            left={css(layout.offset.x)}
            top={css(layout.offset.y)}
            width={css(layout.outSize.width)}
            height={css(layout.outSize.height)}
            viewportWidth={size.width}
            viewportHeight={size.height}
            geometry={canvasGeometryFor(params, geometry, gate, effectiveNoFilm)}
            sourceSize={nativeSize ?? { width: 1000, height: 1000 }}
          />
        )}
      {pair && pairGates && layout && <svg className="crop-overlay" width="100%" height="100%" data-testid="pair-overlay">
        {PAIR_SIDES.map((side) => {
          const r = pairGates[side], x = css(layout.offset.x + r.x * layout.outSize.width), y = css(layout.offset.y + r.y * layout.outSize.height);
          const width = css(r.width * layout.outSize.width), height = css(r.height * layout.outSize.height);
          return <g key={side}><rect x={x} y={y} width={width} height={height} fill="none" stroke={side === pairLayer ? 'var(--accent)' : 'transparent'} strokeWidth={pairPlacing ? 2 : 1} />
            {!pair[side] && <text x={x + width / 2} y={y + height / 2} fill="var(--text)" fontSize={36} textAnchor="middle">+</text>}</g>;
        })}
      </svg>}
      {glError && <div className="canvas-message">{translate('canvas.thisDisplayCannotDrawThePictureWebgl2') + glError}</div>}
      {selection && !engineSession && !lastError && !glError && (
        // A new frame decodes for ~1.1 s; show a skeleton instead of a stale
        // picture so the wait reads as work in progress (UX review D1).
        <div className="canvas-loading" data-testid="canvas-loading" role="status" aria-live="polite">
          <div className="canvas-loading-card">
            <span className="canvas-loading-shimmer" aria-hidden="true" />
            <span className="caption">{redecoding ? translate('canvas.reDecodingWithTheNewSettings')
              : translate('canvas.openingPhotograph')}</span>
          </div>
        </div>
      )}
      {!selection && !glError && <div className="canvas-message canvas-empty" data-testid="canvas-empty">
        <div className="canvas-empty-head">
          <span className="canvas-empty-title">{translate('canvas.noPhotographOpen')}</span>
          <span className="canvas-empty-hint">{translate('canvas.aRawTiffOrJpegOnIts')}</span>
        </div>
        <div className="canvas-empty-actions" onPointerDown={(e) => e.stopPropagation()}
          onKeyDown={(e) => { if (e.code === 'Space') e.stopPropagation(); }}>
          <button className="btn primary" disabled={batch} onClick={() => void openFilesDialog()} title="Ctrl+Shift+O">
            {translate('canvas.openPhotos')}
          </button>
          <button className="btn" disabled={batch} onClick={() => void importFolderDialog()}>{translate('canvas.importFolder')}</button>
        </div>
        <span>{translate('canvas.youCanAlsoDragPhotographsOrA')}</span>
      </div>}
      {layout && cropping && <CropOverlay layout={layout} geometry={geometry} dpr={size.dpr} line={straightenLine} />}
      {cropping && (
        <div className="crop-actions" role="toolbar" aria-label={translate('canvas.cropActions')} onPointerDown={(e) => e.stopPropagation()}>
          <PillMenu<CropAspect>
            disabled={cropGateHeld}
            reason={translate('canvas.theFilmFormatHoldsTheFramingRatio')}
            value={aspectCanonical(geometry.aspect)}
            display={geometry.aspect === 'free' ? cropAspectFallback : undefined}
            options={CROP_ASPECT_PICKER.map((a) => ({ value: a, label: a === 'original' ? t('cropAspectOriginal') : aspectLabel(a) }))}
            onChange={(a) => setGeometry((q) => withPickerAspect(q, a, cropSize))}
            testId="crop-toolbar-aspect"
          />
          <button
            className="btn"
            aria-pressed={cropPortrait}
            disabled={cropGateHeld || geometry.lockedRatio != null || !aspectHasOrientation(geometry.aspect)}
            onClick={() => setGeometry((q) => withAspect(q, aspectTransposed(q.aspect), cropSize))}
            data-testid="crop-toolbar-portrait"
          >
            {translate('canvas.portrait')}
          </button>
          <span className="crop-actions-sep" aria-hidden="true" />
          <button className="btn primary" onClick={applyCrop} data-testid="crop-done">
            {translate('canvas.doneCropping')}
          </button>
          <button className="btn" onClick={cancelCrop} data-testid="crop-cancel">
            {translate('canvas.cancel')}
          </button>
          <button className="btn" onClick={resetCropToOriginal} data-testid="crop-original">
            {translate('canvas.restoreOriginal')}
          </button>
          <span className="caption">{translate('canvas.enterToKeepEscToCancel')}</span>
        </div>
      )}
      {layout && comparing && !cropping && (
        <div
          className="compare-line"
          style={{ left: css(layout.offset.x + layout.outSize.width * comparePosition), top: Math.max(0, css(layout.offset.y)), height: Math.min(size.height, css(layout.outSize.height)) }}
          onPointerDown={(e) => {
            e.stopPropagation();
            (e.target as Element).setPointerCapture?.(e.pointerId);
            drag.current = { kind: 'split' };
          }}
        >
          <span className="compare-label left">{translate('canvas.before')}</span>
          <span className="compare-label right">{translate('canvas.after')}</span>
          <span className="compare-handle" />
        </div>
      )}
      <div className="canvas-corner">
        {textureLimited && <span className="caption" data-testid="preview-limit" style={{ maxWidth: 280 }}>
          {translate('canvas.displayDetailIsLimitedToPixelsExport', { maxTextureSize })}
        </span>}
        {originalFallback && selection && <span className="tier-badge preview" data-testid="camera-preview-badge">
          {developing ? translate('canvas.cameraPreviewLoadingFilmEffect')
            : lastError ? translate('canvas.cameraPreviewFilmEffectFailedToLoad')
              : translate('canvas.cameraPreview')}
        </span>}
        {!originalFallback && badge && selection && (
          <span className={'tier-badge ' + badge} data-testid="tier-badge" title={badge === 'full' ? translate('canvas.renderedFromTheFullResolutionSourceDisplay') : translate('canvas.previewResolutionTheFrameSOwnIs')}>
            {badge === 'full' ? 'full' : 'preview'}
          </span>
        )}
      </div>
    </div>
  );

  const contextEnabled = !!pair && !!pairGates && !batch;
  const contextHole = pairMenuSide ? pair?.[pairMenuSide] : null;
  return (
    <ContextMenu.Root modal={false} open={contextEnabled && pairMenuSide !== null}
      onOpenChange={(open) => {
        const side = open ? contextSide.current : null;
        if (side) setPairLayer(side);
        setPairMenuSide(side);
      }}>
      <ContextMenu.Trigger asChild disabled={!contextEnabled} onContextMenu={(event) => {
        if (!contextEnabled) return;
        contextSide.current = pairSideAt(event.clientX, event.clientY);
        if (!contextSide.current) event.preventDefault();
      }}>
        {picture}
      </ContextMenu.Trigger>
      {pairMenuSide && contextEnabled && (
        <ContextMenu.Portal>
          <ContextMenu.Content className="menu photo-context-menu" data-testid="pair-context-menu" onKeyDown={(event) => event.stopPropagation()}>
            <ContextMenu.Item className="menu-item" onSelect={() => { void choosePairHole(pairMenuSide); }}>{translate('canvas.replaceFrame')}</ContextMenu.Item>
            {contextHole && <>
              <ContextMenu.Item className="menu-item" onSelect={togglePairPlacing}>{translate('canvas.cropThisFrame')}</ContextMenu.Item>
              <ContextMenu.Item className="menu-item" onSelect={() => setPairPlacement(pairMenuSide, () => ({ ...PLACEMENT_DEFAULT }), false)}>{translate('helpResetCrop')}</ContextMenu.Item>
              <ContextMenu.Item className="menu-item" onSelect={() => click(contextHole.path)}>{translate('canvas.openFrameAlone')}</ContextMenu.Item>
              <ContextMenu.Item className="menu-item" onSelect={() => { void setPairHole(pairMenuSide, null); }}>{translate('canvas.removeFrame')}</ContextMenu.Item>
            </>}
          </ContextMenu.Content>
        </ContextMenu.Portal>
      )}
    </ContextMenu.Root>
  );
}

export function isTyping(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  if (!el || !el.tagName) return false;
  if (el.isContentEditable) return true;
  if (el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.tagName === 'BUTTON') return true;
  if (el.tagName === 'INPUT') {
    const type = ((el as HTMLInputElement).type || 'text').toLowerCase();
    return !['checkbox', 'radio', 'button', 'range', 'submit', 'reset'].includes(type);
  }
  return false;
}

function CropOverlay({ layout, geometry, dpr, line }: { layout: Layout; geometry: Geometry; dpr: number; line: { from: Point; to: Point } | null }) {
  const toView = (s: Point) => {
    const o = outputPoint(layout.display, s, layout.native);
    return { x: (layout.offset.x + o.x * layout.outSize.width) / dpr, y: (layout.offset.y + o.y * layout.outSize.height) / dpr };
  };
  const g = geometry;
  const at = (fx: number, fy: number) => toView(rotated(g, { x: g.crop.x + g.crop.width * fx, y: g.crop.y + g.crop.height * fy }, layout.native));
  const corners = [at(0, 0), at(1, 0), at(1, 1), at(0, 1)];
  // Everything outside the frame falls back: an even-odd path fills the canvas
  // minus the (possibly rotated) crop quad, so the eye keeps the picture inside
  // it. The grid, handles and straighten line stay on top.
  const hole = corners.map((p, i) => (i === 0 ? 'M' : 'L') + p.x + ' ' + p.y).join('') + 'Z';
  const dim = 'M0 0H' + layout.viewport.width / dpr + 'V' + layout.viewport.height / dpr + 'H0Z' + hole;
  const lines: [Point, Point][] = [];
  for (const t of [1 / 3, 2 / 3]) {
    lines.push([at(t, 0), at(t, 1)], [at(0, t), at(1, t)]);
  }
  void centre;
  const guide = line ? [toView(line.from), toView(line.to)] as const : null;
  return (
    <svg className="crop-overlay" width="100%" height="100%">
      <path d={dim} fillRule="evenodd" fill="#000" fillOpacity={0.55} />
      <polygon points={corners.map((p) => `${p.x},${p.y}`).join(' ')} fill="none" stroke="var(--selection-frame)" strokeWidth={1.5} />
      {lines.map(([a, b], i) => (
        <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="#ffffff" strokeOpacity={0.6} strokeWidth={1.25} />
      ))}
      {CROP_HANDLES.map((h) => {
        const pos = handlePosition(h);
        const p = at(pos.x, pos.y);
        const horiz = pos.y !== 0.5 && !isCorner(h);
        const w = isCorner(h) ? 11 : horiz ? 22 : 4;
        const hh = isCorner(h) ? 11 : horiz ? 4 : 22;
        return <rect key={h} x={p.x - w / 2} y={p.y - hh / 2} width={w} height={hh} fill="var(--selection-frame)" />;
      })}
      {guide && <g data-testid="straighten-line" stroke="var(--accent)" strokeWidth={1.5}>
        <line x1={guide[0].x} y1={guide[0].y} x2={guide[1].x} y2={guide[1].y} />
        {guide.map((p, i) => <circle key={i} cx={p.x} cy={p.y} r={3} fill="var(--card)" />)}
      </g>}
    </svg>
  );
}
