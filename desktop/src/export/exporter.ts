// Export immutable frame settings. The host grades, crops, converts colour
// and writes atomically; full-resolution pixels never enter the webview.

import { type Adjustments, curveTables, isNeutral, layer2Pixel, layer2Uniforms, gradeRequest } from '@shared/adjustments';
import { type Geometry, GEOMETRY_DEFAULT, frameFilmFormat, isIdentity, outputSize, sourcePoint } from '@shared/geometry';
import { canvasGeometryFor, edgeEffective, gateFramed, resolveFilmEdgeParams, sourceGeometryFor } from '@shared/filmEdge';
import type { FileMetadata, OutputFormat, PairInfo } from '@shared/protocol';
import { decodePair, isPairPath, pairFitRegion, pairSnapshotFor, resolvePairParams, sourcePairLayout, type HalfFramePair } from '@shared/pair';
import { type FilmParams, type FeatureGate, digitalIntermediateActive, normalizeStockPair } from '@shared/params';
import type { RetouchOp } from '@shared/retouch';
import {
  type DecodeSettings, type PackRef, type PackRefs, type Sidecar, LINEAR_PROCESS_VERSION, ORIGINAL_VARIANT_ID,
  decodeSidecar, hasUnsupportedProcessVersion, newSidecar, renderProcessVersion,
} from '@shared/sidecar';
import { packLabel } from '@shared/packRefs';
import type { StockCatalog } from '@shared/stocks';
import { NEW_PHOTO_DEFAULTS, newPhotoSidecar, type NewPhotoDefaults } from '@shared/newPhotoDefaults';
import { latitudeRequest } from '@shared/latitude';
import { buildInstantCaption, framePaperStyle, instantFrameFamily, instantFrameRequest, type InstantCaptionOptions } from '@shared/instantFrame';
import { t } from '../i18n';
import { exportHostPort, type ExportEndpoint } from '../ports/exportHost';
import { baseName, dirName, joinPath, platform } from '../platform';
import { catalogForRecipe, prepareSessionForRecipe } from './recipePrep';
import { type ExportRecipe, extensionOf, hostFormat, resolveTarget, stem, stockToken } from './recipes';
import { ExportTargets, verifyExport, type UnconfirmedExport } from './exportDelivery';
import { captureSource, sourceKey, verifySource } from './exportSource';
export { ExportTargets } from './exportDelivery';

function normalizeFrameStocks(sidecar: Sidecar, catalog: StockCatalog): FilmParams {
  const p = sidecar.params;
  if (!sidecar.packs?.film && !sidecar.packs?.print) return normalizeStockPair(p, catalog);
  // The stored paper is part of the pinned recipe, not a recommendation.
  return !p.scanFilm && catalog.isPositive(p.filmStock) ? { ...p, scanFilm: true } : p;
}

export interface FrameToExport {
  variant?: { id: string; name: string };
  path: string;
  /** Private to native delivery. Proof-only captures do not need these. */
  sourceKey?: string;
  pairKey?: string;
  session?: string;
  processVersion?: number;
  noFilm: boolean;
  params: FilmParams;
  adjustments: Adjustments;
  geometry: Geometry;
  /** Dedicated Cineon exports always use the negative's framing, even when
   * the ordinary photo preview bypasses film simulation. */
  filmGeometry: Geometry;
  filmSourceGeometry: Geometry;
  decode: DecodeSettings;
  gate: FeatureGate;
  native?: { width: number; height: number };
  dateTaken?: string;
  /** The instant card's foot, built at capture time so a batch is consistent. */
  caption?: string;
  development?: number;
  gloss?: number;
  /** The instant card's paper border (`auto` is the stock's own paper). */
  paper?: string;
  scenePlacement?: Record<string, unknown>;
  scenePlacementSide?: 'right';
  sourceGeometry?: Geometry;
  retouch?: RetouchOp[];
  /** The content packs this frame's film/paper came from. */
  packs?: PackRefs;
  pair?: HalfFramePair & { printEffects?: boolean };
}

export type ExportOutcome =
  | UnconfirmedExport
  | { kind: 'written'; path: string; width: number; height: number; carriesEdits: boolean; contentSha256?: string }
  | { kind: 'skipped'; path: string; reserved?: true }
  | { kind: 'cancelled' }
  | { kind: 'failed'; message: string };

export function hostWrites(methods: readonly string[] | undefined): boolean {
  return !!methods?.includes('export_frame');
}

export async function targetFor(r: ExportRecipe, f: Pick<FrameToExport, 'path' | 'params' | 'dateTaken'>, catalog: StockCatalog) {
  const dir0 = r.folder.kind === 'fixed' ? r.folder.path : dirName(f.path);
  const dir = r.subfolder.trim() ? joinPath(dir0, r.subfolder.trim()) : dir0;
  const name = baseName(f.path).replace(/\.[^.]+$/, '');
  const date = f.dateTaken ? new Date(f.dateTaken) : new Date();
  const base = stem(r, {
    originalName: name,
    filmStock: stockToken(catalog.stock(f.params.filmStock)?.name ?? f.params.filmStock),
    printStock: f.params.scanFilm ? 'Scan' : stockToken(catalog.stock(f.params.printStock)?.name ?? f.params.printStock),
    date: Number.isFinite(date.getTime()) ? date : new Date(),
  });
  return { dir, base };
}

export interface SelectedExportFrame {
  path: string;
  sidecar: Sidecar;
  nativeSizePending?: boolean;
  session?: string;
  native?: { width: number; height: number };
  dateTaken?: string;
  metadata?: FileMetadata | null;
  pair?: HalfFramePair | null;
  pairInfo?: PairInfo | null;
}

export type PreparedExportFrame = { path: string; frame: FrameToExport } | {
  path: string; error: string; incompatible?: true;
  // A null list means the pair could not be decoded. Never replace an
  // existing file in that batch without knowing what the pair references.
  pairInputs?: readonly string[] | null;
};

function snapshotGeometry(sidecar: Sidecar, params: FilmParams, gate: FeatureGate) {
  const noFilm = sidecar.noFilm === true;
  return {
    noFilm,
    geometry: canvasGeometryFor(params, sidecar.geometry, gate, noFilm),
    sourceGeometry: sourceGeometryFor(params, sidecar.geometry, gate, noFilm) ?? GEOMETRY_DEFAULT,
    filmGeometry: canvasGeometryFor(params, sidecar.geometry, gate),
    filmSourceGeometry: sourceGeometryFor(params, sidecar.geometry, gate) ?? GEOMETRY_DEFAULT,
  };
}

/** Freeze every frame before starting the batch, without opening it in the
 * editor or saving derived settings back to its sidecar. Only small metadata
 * is retained; the host opens and releases each private image in sequence. */
export async function captureExportFrames(
  paths: readonly string[], selected: SelectedExportFrame | null, catalog: StockCatalog,
  gate: FeatureGate, recalculateEffectsAfterCrop: boolean, cancelled: () => boolean = () => false,
  newPhotoDefaults: NewPhotoDefaults = NEW_PHOTO_DEFAULTS,
  caption: { enabled: boolean; custom: string } & InstantCaptionOptions = { enabled: false, custom: '' },
  finish: { development: number; gloss: number; paper?: string } = { development: 1, gloss: 0 },
  output?: { format: ExportRecipe['format']; processVersions: readonly number[] },
): Promise<PreparedExportFrame[]> {
  const current = selected ? structuredClone(selected) : null;
  // Keep unsaved edits, but never use the preview session as a full source.
  if (current?.nativeSizePending && !current.pair) {
    current.session = undefined;
    current.native = undefined;
    current.metadata = undefined;
    current.dateTaken = undefined;
  }
  const frozenGate = structuredClone(gate);
  const target = output && structuredClone(output);
  const bindSource = target && platform().kind === 'tauri';
  // Capture preferences before the first sidecar read: changing settings
  // while metadata loads must not give untouched frames different defaults.
  const defaults = { ...newPhotoDefaults };
  const captionDefaults = { ...caption };
  const finishDefaults = { ...finish };
  const instantFor = (sidecar: Sidecar, meta: FileMetadata | null | undefined, filmStock: string) => {
    const instant = sidecar.instant;
    const enabled = instant?.captionEnabled ?? captionDefaults.enabled;
    const text = enabled ? buildInstantCaption({
      date: meta?.datetime_original,
      film: catalog.stock(filmStock)?.name ?? filmStock,
      shutterS: meta?.shutter_s,
      aperture: meta?.aperture,
      iso: meta?.iso,
      custom: instant?.captionText ?? captionDefaults.custom,
    }, { ...captionDefaults, ...instant?.captionFields }) : '';
    return {
      caption: text,
      development: instant?.development ?? finishDefaults.development,
      gloss: instant?.gloss ?? finishDefaults.gloss,
      paper: sidecar.border ?? finishDefaults.paper,
    };
  };
  const result: PreparedExportFrame[] = [];
  for (const path of [...paths]) {
    if (cancelled()) break;
    const pairPath = isPairPath(path);
    let pairInputs: string[] | null | undefined = pairPath ? null : undefined;
    try {
      const active = path === current?.path ? current : null;
      const fileKey = bindSource ? await captureSource(path, active) : undefined;
      // Reserve both originals even if the first probe, sidecar or process
      // check fails. The open pair may have unsaved changes.
      const pair = pairPath ? active?.pair ?? decodePair(await platform().pairLoad(path)) : null;
      if (pair) pairInputs = [pair.left, pair.right].flatMap(hole => hole ? [hole.path] : []);
      const pairKey = bindSource && pairInputs?.length === 2 ? await sourceKey(pairInputs) : undefined;
      const saved = active ? null : await platform().sidecarLoad(path);
      const sidecar = active?.sidecar ?? structuredClone(saved == null
        ? isPairPath(path) ? newSidecar() : newPhotoSidecar(catalog, defaults)
        : decodeSidecar(saved));
      // The export page knows its target before probing sources. Other
      // consumers can still capture a snapshot without choosing a format.
      if (target) {
        const error = hasUnsupportedProcessVersion(sidecar, target.processVersions)
          ? t('recipePrep.unsupportedPhotographProcessVersion')
          : pv2OutputRefusal(target.format, sidecar, catalog, frozenGate, !!active?.pair || isPairPath(path));
        if (error) {
          result.push({ path, error, incompatible: true, pairInputs });
          continue;
        }
      }
      const doc = sidecar.document;
      const variant = { id: doc?.activeVariantId ?? ORIGINAL_VARIANT_ID,
        name: doc?.variants.find((v) => v.id === doc.activeVariantId)?.name ?? '' };
      const processVersion = renderProcessVersion(sidecar);
      const frameCatalog = catalogForRecipe(catalog, sidecar.params, sidecar.packs);
      if (pairPath) {
        if (!pair) throw new Error(t('exporter.theHalfFramePairRecipeCannotBe'));
        const shots: PairInfo = {};
        for (const side of ['left', 'right'] as const) {
          const hole = pair[side];
          if (!hole) throw new Error(t('exporter.fillBothHalfFrameHolesBeforeExporting'));
          const known = active?.pairInfo?.[side];
          shots[side] = known ?? { ...(await exportHostPort().probe(hole.path)), available: true };
          if (!shots[side]?.available) throw new Error(shots[side]?.error ?? t('exporter.aHalfFramePhotographCannotBeRead'));
        }
        const native = sourcePairLayout(pair, { left: shots.left, right: shots.right }).size;
        const params = resolvePairParams(normalizeFrameStocks(sidecar, frameCatalog), pair,
          shots.left?.metadata ?? null, shots.right?.metadata ?? null, frameCatalog);
        const captionMeta = shots.left?.metadata ?? shots.right?.metadata ?? null;
        result.push({ path, frame: structuredClone({ path, variant, sourceKey: fileKey, pairKey, session: active?.session, params, processVersion,
          adjustments: sidecar.adjustments, ...snapshotGeometry(sidecar, params, frozenGate), packs: sidecar.packs,
          decode: sidecar.decode, gate: frozenGate, native, pair: pairSnapshotFor(pair, params),
          dateTaken: shots.left?.metadata?.datetime_original ?? shots.right?.metadata?.datetime_original,
          ...instantFor(sidecar, captionMeta, params.filmStock),
          scenePlacement: sidecar.placementNeedsFit ? { ...latitudeRequest(params.sceneLatitude), region: pairFitRegion(pair, params.placementIsRight) } : undefined,
          scenePlacementSide: sidecar.placementNeedsFit && params.placementIsRight ? 'right' : undefined,
        }) });
        continue;
      }
      const info = active?.native && active.metadata !== undefined ? null : await exportHostPort().probe(path);
      const native = active?.native ?? (info ? { width: info.width, height: info.height } : undefined);
      if (!native || native.width <= 0 || native.height <= 0) throw new Error(t('exporter.thePhotographHasNoUsableDimensions'));
      let params = { ...normalizeFrameStocks(sidecar, frameCatalog) };
      // The editor resolves its gate on full decode. A saved edit can leave
      // the editor earlier, so complete that same step on the frozen copy.
      const geometry = !active?.native && edgeEffective(params.filmEdge, frozenGate, sidecar.noFilm)
        ? gateFramed(sidecar.geometry, params.filmEdge, native) : sidecar.geometry;
      params.filmFormatMM = frameFilmFormat(params.filmSide, params.sideLengthMM, geometry, native, recalculateEffectsAfterCrop);
      params = resolveFilmEdgeParams(params, geometry, active?.metadata ?? info?.metadata ?? null, frameCatalog, native);
      const captionMeta = active?.metadata ?? info?.metadata ?? null;
      result.push({ path, frame: structuredClone({
        path, variant, sourceKey: fileKey, session: active?.session, params, processVersion, adjustments: sidecar.adjustments,
        ...snapshotGeometry({ ...sidecar, geometry }, params, frozenGate), packs: sidecar.packs,
        decode: sidecar.decode, gate: frozenGate, native,
        dateTaken: active?.dateTaken ?? info?.metadata.datetime_original,
        ...instantFor(sidecar, captionMeta, params.filmStock),
        scenePlacement: sidecar.placementNeedsFit ? latitudeRequest(params.placementIsRight ? params.sceneLatitudeOther : params.sceneLatitude) : undefined,
        ...(sidecar.retouch?.length ? { retouch: sidecar.retouch } : {}),
      }) });
    } catch (e) {
      // An unreadable sidecar must never silently turn into a default export.
      result.push({ path, error: e instanceof Error ? e.message : String(e), pairInputs });
    }
  }
  return result;
}

/** Legacy CPU reference for surface tests. Production export uses export_frame. */
export function filePixels(
  src: Uint16Array,
  srcSize: { width: number; height: number },
  g: Geometry,
  a: Adjustments,
  out: { width: number; height: number },
  midGrey: number,
): Uint16Array {
  // The neutral full-size export is already the file's RGB16. Running the
  // sampler and the whole grade for every pixel cost ~5 s for 33 MP. Keep an
  // independent result and the same opaque alpha as the general path.
  if (isIdentity(g) && (!a.enabled || isNeutral(a)) && out.width === srcSize.width && out.height === srcSize.height) {
    const copy = src.slice(0, out.width * out.height * 4);
    for (let i = 3; i < copy.length; i += 4) copy[i] = 65535;
    return copy;
  }
  const u = layer2Uniforms(a, midGrey);
  const tables = u.curvesActive ? curveTables(a.curves) : null;
  const { width: W, height: H } = srcSize;
  const res = new Uint16Array(out.width * out.height * 4);
  const k = 1 / 65535;
  for (let y = 0; y < out.height; y++) {
    for (let x = 0; x < out.width; x++) {
      const s = sourcePoint(g, { x: (x + 0.5) / out.width, y: (y + 0.5) / out.height }, srcSize);
      const fx = Math.min(Math.max(s.x * W - 0.5, 0), W - 1);
      const fy = Math.min(Math.max(s.y * H - 0.5, 0), H - 1);
      const x0 = Math.floor(fx);
      const y0 = Math.floor(fy);
      const x1 = Math.min(x0 + 1, W - 1);
      const y1 = Math.min(y0 + 1, H - 1);
      const tx = fx - x0;
      const ty = fy - y0;
      const c: [number, number, number] = [0, 0, 0];
      for (let ch = 0; ch < 3; ch++) {
        const p00 = src[(y0 * W + x0) * 4 + ch]!;
        const p01 = src[(y0 * W + x1) * 4 + ch]!;
        const p10 = src[(y1 * W + x0) * 4 + ch]!;
        const p11 = src[(y1 * W + x1) * 4 + ch]!;
        c[ch] = ((p00 * (1 - tx) + p01 * tx) * (1 - ty) + (p10 * (1 - tx) + p11 * tx) * ty) * k;
      }
      const [r, gg, b] = layer2Pixel(c, u, tables, s.x, s.y);
      const o = (y * out.width + x) * 4;
      res[o] = Math.round(r * 65535);
      res[o + 1] = Math.round(gg * 65535);
      res[o + 2] = Math.round(b * 65535);
      res[o + 3] = 65535;
    }
  }
  return res;
}

export function outputFor(r: ExportRecipe, g: Geometry, native: { width: number; height: number }) {
  const o = outputSize(g, native);
  if (!r.longEdge || r.longEdge >= Math.max(o.width, o.height)) return o;
  const k = r.longEdge / Math.max(o.width, o.height);
  return { width: Math.max(1, Math.round(o.width * k)), height: Math.max(1, Math.round(o.height * k)) };
}

export interface ExportJob {
  session: string;
  progressId: string;
}
export interface ExportControl {
  processVersions?: readonly number[];
  tiffOptions?: readonly string[];
  frameOptions?: readonly string[];
  outputFormats?: readonly OutputFormat[];
  cancelled?: () => boolean;
  active?: (job: ExportJob | null) => void;
  /** Persist the actual candidate name before final source validation, including suffix retries. */
  beforeWrite?: (target: { path: string; overwrite: boolean }) => Promise<void>;
  /** Where to send the job. A batch lane passes one of its pool workers;
   * ordinary exports use the interactive host. */
  transport?: ExportEndpoint;
  /** Shared by all lanes of one batch. */
  targets?: ExportTargets;
}
let exportSerial = 0;

const modernFormatLabels = { webp: 'WebP', avif: 'AVIF', jxl: 'JPEG XL', exr: 'OpenEXR' } as const;

function checkedHostFormat(recipe: ExportRecipe, outputFormats: ExportControl['outputFormats']): OutputFormat {
  const format = hostFormat(recipe);
  if (format === 'png16' && !outputFormats?.includes(format)) {
    throw new Error(t('exporter.thisEngineDoesNotSupport16Bit'));
  }
  if ((format === 'webp' || format === 'avif' || format === 'jxl' || format === 'exr') && !outputFormats?.includes(format)) {
    throw new Error(t('exporter.thisEngineDoesNotSupportFormat', { format: modernFormatLabels[format] }));
  }
  return format;
}

/** Ordinary output follows the saved display mode. DI requires film simulation
 * and uses the negative's film-side geometry and placement. */
export function diMaskRefusal(format: ExportRecipe['format'], adjustments: Adjustments) {
  return format === 'di' && adjustments.local?.length ? t('exporter.diLocalMasks') : null;
}

/** Match the host's effective view. A half-frame format alone is not a
 * pair, and a dormant DI flag on a scan, slide or bypass is not a DI view. */
export function pv2OutputRefusal(
  format: ExportRecipe['format'], photo: Pick<Sidecar, 'params' | 'noFilm' | 'processVersion' | 'packs'>,
  catalog: StockCatalog, gate: FeatureGate, pair: boolean,
): string | null {
  if (photo.processVersion !== LINEAR_PROCESS_VERSION) return null;
  const { params } = photo;
  if (pair || (gate.overscan && params.filmEdge.pair))
    return t('leftRail.linearImageProcessingPv2') + ' · ' + t('masksAndFrameTab.unavailableForAHalfFramePair');
  if (format !== 'di') {
    if (photo.noFilm || !gate.digitalIntermediate || !params.digitalIntermediate) return null;
    // An active stock cannot establish the polarity of a different pinned version.
    const film = catalogForRecipe(catalog, params, photo.packs).stock(params.filmStock);
    if (!digitalIntermediateActive(params, film?.type === 'positive')) return null;
    if (!film?.type) return t('libraryView.filmStock') + ' · ' + params.filmStock + ' · ' + t('packCards.unavailable');
  }
  return t('leftRail.digitalIntermediateUsesProcessVersion1');
}

function recipeView(r: ExportRecipe, f: FrameToExport, control: ExportControl, catalog: StockCatalog) {
  const di = r.format === 'di', noFilm = !di && f.noFilm;
  if (di && f.noFilm) throw new Error('Enable film simulation before exporting a Digital Intermediate.');
  const refusal = diMaskRefusal(r.format, f.adjustments)
    ?? pv2OutputRefusal(r.format, f, catalog, f.gate, !!f.pair || isPairPath(f.path));
  if (refusal) throw new Error(refusal);
  if (noFilm) {
    if (f.pair || isPairPath(f.path) || f.params.filmEdge.pair)
      throw new Error('Export without film simulation is unavailable for half-frame pairs. Enable film simulation.');
    if (!(control.frameOptions ? control.frameOptions.includes('no-film') : f.gate.noFilm))
      throw new Error('This engine cannot export without film simulation. Update the engine or enable film simulation.');
  }
  return {
    ...(noFilm ? { no_film: true } : {}),
    geometry: di ? f.filmGeometry : f.geometry,
    source_geometry: di ? f.filmSourceGeometry : f.sourceGeometry ?? GEOMETRY_DEFAULT,
    scene_placement: noFilm ? undefined : f.scenePlacement,
    scene_placement_side: noFilm ? undefined : f.scenePlacementSide,
  };
}

export function missingBorderMessage(ref: PackRef): string {
  const label = packLabel([ref]);
  return t('exporter.missingBorderPackInstallItReLink', { label });
}

function instantRequest(recipe: ExportRecipe, frame: FrameToExport, control: ExportControl) {
  if (recipe.format === 'di' || recipe.format === 'exr' || frame.noFilm || !recipe.instantFrame || !instantFrameFamily(frame.params.filmStock)) return undefined;
  const ref = frame.packs?.border;
  const style = framePaperStyle(frame.paper, ref);
  if (!style && ref) throw new Error(missingBorderMessage(ref));
  const supportsPaper = !control.frameOptions || control.frameOptions.includes('instant-paper');
  if (ref && !supportsPaper) {
    throw new Error(t('exporter.thisEngineCannotExportThePinnedBorder'));
  }
  return instantFrameRequest(frame.params.filmStock, true, frame.caption, {
    development: frame.development, gloss: frame.gloss, paperStyle: supportsPaper ? style : undefined,
  });
}

function watermarkRequest(recipe: ExportRecipe, options: readonly string[] | undefined) {
  if (recipe.format === 'exr') return undefined;
  if (recipe.format === 'di' || !recipe.watermark?.text) return undefined;
  const font = recipe.watermark.font;
  if (font && font !== 'sans' && !options?.includes('watermark-font')) {
    throw new Error(t('exporter.thisEngineCannotUseTheSelectedWatermark'));
  }
  return recipe.watermark;
}

export async function exportFrame(
  recipe: ExportRecipe, frame: FrameToExport, catalog: StockCatalog,
  methods: readonly string[] | undefined, control: ExportControl = {},
): Promise<ExportOutcome> {
  // Freeze synchronously, before directory/name resolution yields to the UI.
  const r = structuredClone(recipe);
  const f = structuredClone(frame);
  const started = performance.now();
  const cancelled = () => control.cancelled?.() ?? false;
  try {
    if (cancelled()) return { kind: 'cancelled' };
    const instant = instantRequest(r, f, control);
    const watermark = watermarkRequest(r, control.frameOptions);
    const prepared = await prepareSessionForRecipe(null, undefined, f, { catalog, processVersions: control.processVersions, syncSession: false });
    const view = recipeView(r, f, control, catalog);
    if (f.pair && !methods?.includes('open_pair')) throw new Error(t('exporter.thisEngineCannotExportHalfFramePairs'));
    if ((r.format === 'tiff' || r.format === 'di') &&
        ((r.tiffCompression && r.tiffCompression !== 'none' && !control.tiffOptions?.includes(r.tiffCompression)) ||
         (r.format === 'tiff' && r.embedsPreview && !control.tiffOptions?.includes('preview-page'))))
      throw new Error(t('exporter.thisEngineDoesNotSupportTheSelected'));
    if (r.format === 'di') {
      if (!methods?.includes('export_cineon') || !f.gate.digitalIntermediate)
        throw new Error(t('exporter.thisEngineCannotExportCineonDigitalIntermediate'));
    } else if (!hostWrites(methods)) {
      throw new Error(t('exporter.thisEngineDoesNotSupportCompleteFrame'));
    }
    const format = checkedHostFormat(r, control.outputFormats);
    const { dir, base } = await targetFor(r, f, catalog);
    await platform().ensureDir(dir);
    const extension = extensionOf(r);
    const firstPath = joinPath(dir, `${base}.${extension}`);
    const targets = control.targets ?? new ExportTargets();
    targets.protect(f);
    // Session IDs are local to the interactive host, not portable to a pool
    // worker. A worker must decode this job's source using the frozen recipe.
    const session = control.transport ? undefined : f.session;
    const transport = control.transport ?? exportHostPort().endpoint();
    const request = {
      session, source_path: f.path, params: prepared.params, decode: prepared.decode, profile_roots: prepared.profileRoots,
      process_version: prepared.processVersion,
      ...gradeRequest(f.adjustments, r.format === 'di' ? undefined : prepared.processVersion), ...view,
      ...(prepared.retouch.length ? { retouch: prepared.retouch } : {}),
      pair: f.pair, instant_frame: instant, watermark,
      format, quality: r.format === 'jpeg' ? r.quality : undefined,
      tiff_compression: r.format === 'tiff' || r.format === 'di' ? r.tiffCompression ?? 'none' : undefined,
      embed_preview: r.format === 'tiff' ? r.embedsPreview ?? false : undefined,
      color_space: r.colorSpace, long_edge: r.format === 'di' ? 0 : r.longEdge,
    };
    const write = async (): Promise<ExportOutcome> => {
      const exists = (path: string) => platform().pathExists(path);
      if (cancelled()) return { kind: 'cancelled' };
      if (r.existing !== 'addSuffix' && targets.has(firstPath)) {
        return r.existing === 'skip' ? { kind: 'skipped', path: firstPath, reserved: true }
          : { kind: 'failed', message: t('exporter.protectedTarget', { path: firstPath }) };
      }
      for (let attempt = 0; ; attempt++) {
        if (cancelled()) return { kind: 'cancelled' };
        const target = await resolveTarget(dir, base, extension, r.existing,
          async (path) => r.existing === 'addSuffix' ? !await targets.reserve(path, exists) : exists(path), joinPath);
        if (!target) return cancelled() ? { kind: 'cancelled' } : { kind: 'skipped', path: firstPath };
        if (target.overwrite && targets.unreadablePair) {
          return { kind: 'failed', message: t('exporter.unknownPairInputs', { path: target.path }) };
        }
        if (cancelled()) return { kind: 'cancelled' };
        // Revalidate inside the writer queue and on every suffix retry,
        // after all waits for destination names, before any write request.
        if (control.beforeWrite) {
          await control.beforeWrite(target);
          if (cancelled()) return { kind: 'cancelled' };
        }
        if (platform().kind === 'tauri') {
          await verifySource(f);
          if (cancelled()) return { kind: 'cancelled' };
        }
        const job = { session: session ?? '', progressId: `export-${Date.now()}-${++exportSerial}` };
        control.active?.(job);
        const result = await verifyExport(target, () => transport.request(r.format === 'di' ? 'export_cineon' : 'export_frame', {
          ...request, path: target.path, overwrite: target.overwrite, progress_id: job.progressId,
        }, { timeoutMs: 1_800_000 }));
        // A late arrival belongs to someone else. Keep it protected from later lanes too.
        targets.hold(target.path);
        if (result.kind === 'conflict') {
          if (cancelled()) return { kind: 'cancelled' };
          if (r.existing === 'skip') return { kind: 'skipped', path: target.path };
          if (r.existing !== 'addSuffix' || attempt >= 8)
            return { kind: 'failed', message: t('exporter.lateConflict', { path: target.path }) };
          // The suffix reservation stays held. Resolve a different name.
          continue;
        }
        if (result.kind === 'unconfirmed') return result;
        const { width, height, timings } = result;
        const totalMs = Math.round(performance.now() - started);
        if (!control.transport || totalMs >= 5000) {
          platform().log('info', `export (${format}, ${width}x${height}) host ms: ${JSON.stringify(timings ?? {})} · TOTAL ${totalMs}`);
        }
        return { kind: 'written', path: target.path, width, height, carriesEdits: r.format !== 'di',
          ...(result.contentSha256 && { contentSha256: result.contentSha256 }) };
      }
    };
    return await (r.existing !== 'addSuffix' ? targets.writeInOrder(firstPath, write) : write());
  } catch (e) {
    if (cancelled() && (e as { code?: string } | null)?.code === 'cancelled') return { kind: 'cancelled' };
    return { kind: 'failed', message: e instanceof Error ? e.message : String(e) };
  } finally {
    control.active?.(null);
  }
}
/** No file I/O or full-frame pixel IPC: prove the same frozen export snapshot.
 * JPEG proof is before lossy compression, as on Mac. */
export async function renderProof(
  recipe: ExportRecipe, frame: FrameToExport, catalog: StockCatalog, methods: readonly string[] | undefined,
  display: 'srgb' | 'display-p3', edge: number, generation: number, control: ExportControl = {},
) {
  if (!methods?.includes('render_proof')) throw new Error(t('exporter.thisEngineDoesNotSupportExportSoft'));
  if (recipe.format === 'di' && !methods.includes('export_cineon')) throw new Error(t('exporter.cineonDigitalIntermediateProofingIsNotAvailable'));
  const r = structuredClone(recipe), f = structuredClone(frame);
  const format = r.format === 'di' ? 'di' : checkedHostFormat(r, control.outputFormats);
  const instant = instantRequest(r, f, control);
  const watermark = watermarkRequest(r, control.frameOptions);
  const prepared = await prepareSessionForRecipe(null, undefined, f, { catalog, processVersions: control.processVersions, syncSession: false });
  const view = recipeView(r, f, control, catalog);
  if (f.pair && !methods.includes('open_pair')) throw new Error(t('exporter.thisEngineCannotSoftProofHalfFrame'));
  const job = { session: f.session ?? '', progressId: `proof-${Date.now()}-${++exportSerial}` };
  if (control.cancelled?.()) return null;
  control.active?.(job);
  try {
    const proof = await exportHostPort().renderProof({
      session: f.session, source_path: f.path, params: prepared.params,
      process_version: prepared.processVersion,
      profile_roots: prepared.profileRoots,
      decode: prepared.decode,
      ...gradeRequest(f.adjustments, r.format === 'di' ? undefined : prepared.processVersion), ...view, format,
      ...(prepared.retouch.length ? { retouch: prepared.retouch } : {}),
      pair: f.pair,
      instant_frame: instant,
      watermark,
      color_space: r.colorSpace, long_edge: r.format === 'di' ? 0 : r.longEdge,
      display, proof_long_edge: Math.max(1, Math.min(4096, Math.ceil(edge))), generation, progress_id: job.progressId,
    });
    return control.cancelled?.() ? null : proof;
  } finally { control.active?.(null); }
}
export async function exportCube(printStock: string, suggested: string): Promise<string | null> {
  const p = await platform().pickSave('Export .cube', suggested, 'cube');
  if (!p) return null;
  const r = await exportHostPort().exportCube(printStock, p);
  return r.path;
}
