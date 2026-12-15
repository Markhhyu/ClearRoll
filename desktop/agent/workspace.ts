import { mkdtemp, readFile, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { captureExportFrames, exportFrame, type FrameToExport } from '../src/export/exporter';
import projectTools from './project-tools.json';
import { decodeRecipes, type ExportRecipe } from '../src/export/recipes';
import { catalogForRecipe, prepareSessionForRecipe } from '../src/export/recipePrep';
import { installPackPort, packPort, type PackStock } from '../src/ports/packs';
import { curveTables, syncParametric, wireAdjustments } from '../src/shared/adjustments';
import { gateFramed, edgeEffective } from '../src/shared/filmEdge';
import { fitted } from '../src/shared/geometry';
import { analyzePixels, diffPixels, type PixelBufferLike } from '../src/shared/imageStats';
import { applyLatitudeFit, latitudeRequest, type LatitudeReply } from '../src/shared/latitude';
import { packRefsFor } from '../src/shared/packRefs';
import { decodePair, isPairPath, pairFitRegion, type HalfFramePair } from '../src/shared/pair';
import {
  encodeSceneCurve,
  featureGate,
  filmFrameNamed,
  normalizeStockPair,
  type FeatureGate,
} from '../src/shared/params';
import type { HelloResult, OpenResult, ProbeResult, RenderViewResult } from '../src/shared/protocol';
import { RENDER_PREFERENCES_DEFAULT, renderPreferences, type RenderPreferences } from '../src/shared/renderPreferences';
import { canSaveSidecar, decodeSidecar, encodeSidecar, legacyProcessVersions, newSidecar, renderProcessVersion, type PackRef, type Sidecar } from '../src/shared/sidecar';
import { StockCatalog } from '../src/shared/stocks';
import { isRawPath, WB_KELVIN } from '../src/shared/whiteBalance';
import { setHost } from './host';
import { FileService, NativeHost, absolute, here } from './io';
import { setFiles } from './platform';
import { Refused, document, fields, merge, validate } from './schema';
import type { ToolArgs } from './tools';

export interface Result {
  body: unknown;
  preview?: string;
  temporary?: string;
}

type PreparedRender = Awaited<ReturnType<Workspace['prepareRender']>>;
type PreviewWriter = (prepared: PreparedRender, output?: string, longEdge?: number) => Promise<Result>;

function viewRequest({ request }: PreparedRender, longEdge: number) {
  return { ...request, tier: 'preview', display: 'srgb', long_edge: longEdge, generation: 1 };
}

export class Workspace {
  files = new FileService();
  engine: NativeHost | null = null;
  catalog: StockCatalog | null = null;
  private builtinCatalog: StockCatalog | null = null;
  hello!: HelloResult;
  gate!: FeatureGate;
  path = '';
  sid = '';
  sidecar!: Sidecar;
  pair: HalfFramePair | null = null;
  info!: ProbeResult;
  opened!: OpenResult;
  frame!: FrameToExport;
  private sessionKey = '';
  private retouchKey: string | undefined = '';
  sourceStamp = '';
  rendering: RenderPreferences = { ...RENDER_PREFERENCES_DEFAULT };

  constructor() {
    setFiles(this.files);
    installPackPort({
      ...packPort(),
      profileRoots: (refs) => this.files.call<string[]>('profile_roots', { refs }),
    });
  }

  async status() {
    return this.files.call<Record<string, unknown>>('status');
  }

  async start() {
    if (!this.catalog) {
      const file = process.env.CLEARROLL_AGENT_CATALOG || process.env.SPEKTRALAB_AGENT_CATALOG || join(here, 'StockCatalog.json');
      this.catalog = new StockCatalog(JSON.parse(await readFile(file, 'utf8')).stocks);
    }
    if (!this.engine) {
      this.engine = new NativeHost();
      setHost(this.engine);
      this.hello = await this.engine.result<HelloResult>('hello');
      this.gate = featureGate(
        this.hello.capabilities?.backend?.unsupported_features,
        this.rendering.diBlueCompensation,
        this.hello.view_options?.includes('no_film'),
      );
    }
  }

  async load(path: string) {
    await this.start();
    path = absolute(path);
    this.sidecar = decodeSidecar(await this.files.call('sidecar_load', { path }));
    this.pair = isPairPath(path) ? decodePair(JSON.parse(await readFile(path, 'utf8'))) : null;
    if (isPairPath(path) && !this.pair) throw new Refused('Invalid half-frame pair document');
    this.info = await this.engine!.result<ProbeResult>('probe', { path });
    const md = await stat(path);
    const stamp = JSON.stringify([md.size, md.mtimeMs]);
    if ((this.path !== path || this.sourceStamp !== stamp) && this.sid) {
      await this.engine!.result('close', { session: this.sid });
      this.sid = '';
    }
    this.sourceStamp = stamp;
    this.path = path; // Read-only inspection also works for a partially filled pair.
  }

  private async refreshProfileStocks() {
    const active = await this.files.call<Array<PackStock & { pack: PackRef }>>('profile_stocks');
    if (!active.length) return;
    const builtin = this.builtinCatalog!;
    const builtinIds = new Set(builtin.stocks.map((stock) => stock.id));
    const appended = active.filter((stock) => !builtinIds.has(stock.id)).map((stock) => ({
      id: stock.id,
      name: stock.name ?? stock.id,
      stage: stock.stage ?? 'filming',
      use: stock.use ?? 'still',
      type: stock.type ?? null,
      targetPrint: stock.targetPrint ?? null,
      monochrome: stock.monochrome === true,
      hasPreviewLUT: false,
      pack: { id: stock.pack.id, version: stock.pack.version },
    }));
    this.catalog = new StockCatalog([...builtin.stocks, ...appended]);
  }

  async prepareFor(sidecar: Sidecar): Promise<FrameToExport> {
    const [item] = await captureExportFrames(
      [this.path],
      {
        path: this.path,
        sidecar,
        session: this.sid || undefined,
        native: { width: this.info.width, height: this.info.height },
        metadata: this.info.metadata,
        pair: this.pair,
        pairInfo: this.info.pair_info,
      },
      this.catalog!,
      this.gate,
      this.rendering.recalculateEffectsAfterCrop,
    );
    if (!item || 'error' in item) throw new Refused(item && 'error' in item ? item.error : 'Cannot prepare frame');
    return item.frame;
  }

  async prepare() {
    this.frame = await this.prepareFor(this.sidecar);
    this.sidecar.params = structuredClone(this.frame.params);
  }

  async ensureSession(sidecar: Sidecar, frame: FrameToExport, filmOnly = false) {
    const process_version = renderProcessVersion(sidecar, this.hello?.process_versions ?? legacyProcessVersions);
    const noFilm = sidecar.noFilm && !filmOnly;
    if (noFilm && (this.pair || isPairPath(this.path) || sidecar.params.filmEdge.pair)) {
      throw new Refused('Developing without film simulation is unavailable for half-frame pairs. Enable film simulation.');
    }
    if (noFilm && !this.gate.noFilm) {
      throw new Refused('This engine cannot develop without film simulation. Update the engine or select a film stock.');
    }
    const { film, print } = frame.packs ?? {};
    // The host searches a shared root list by bare stock ID. Versions of one
    // pack can contain both names, so mixed roots can shadow either pin.
    if (film && print && film.id === print.id && film.version !== print.version) {
      throw new Refused('Film and paper pin different versions of the same profile pack. Re-link both in the desktop stock picker.');
    }
    const { profileRoots: profile_roots, params, decode, retouch, retouchDigest } =
      await prepareSessionForRecipe(null, undefined, frame, {
        catalog: this.catalog!, processVersions: this.hello.process_versions, syncSession: false,
      });
    // Match the native agent's file-open path. Reusing resident Bayer data
    // for a new white balance can round differently from a fresh decode.
    // Profile roots matter even when two pack versions share a stock ID.
    const key = JSON.stringify([process_version, profile_roots, decode]);
    if (this.sid && key !== this.sessionKey) {
      await this.engine!.result('close', { session: this.sid });
      this.sid = '';
    }
    if (!this.sid) {
      this.opened = await this.engine!.result<OpenResult>(this.pair ? 'open_pair' : 'open', {
        path: this.path,
        process_version,
        params,
        profile_roots,
        pair: frame.pair,
        decode: decode ?? undefined,
      });
      this.sid = this.opened.session;
      this.retouchKey = '';
    } else if (this.pair) {
      this.opened = await this.engine!.result<OpenResult>('update_pair', {
        session: this.sid,
        process_version,
        params,
        profile_roots,
        pair: frame.pair,
      });
    }
    this.sessionKey = key;
    // A reused MCP session must also forget strokes removed from the sidecar.
    if (!this.pair && retouchDigest !== this.retouchKey) {
      // The host may have applied part of the stack before reporting an error.
      this.retouchKey = undefined;
      await this.engine!.result('retouch_sync', { session: this.sid, ops: retouch });
      this.retouchKey = retouchDigest;
    }
    frame.session = this.sid;
    return { params, noFilm, process_version, profile_roots };
  }

  async prepareRender(sidecar: Sidecar, frame: FrameToExport, filmOnly = false) {
    const { params, noFilm, process_version, profile_roots } = await this.ensureSession(sidecar, frame, filmOnly);
    const request = {
      session: this.sid,
      process_version,
      params,
      profile_roots,
      adjustments: wireAdjustments(frame.adjustments),
      ...(noFilm ? { no_film: true } : {}),
      geometry: filmOnly ? frame.filmGeometry : frame.geometry,
      source_geometry: filmOnly ? frame.filmSourceGeometry : frame.sourceGeometry,
    };
    return { frame, request };
  }

  async develop(filmOnly = false) {
    await this.prepare();
    // DI prepares the film negative even when ordinary output bypasses it.
    const prepared = await this.prepareRender(this.sidecar, this.frame, filmOnly);
    await this.engine!.result('render_view', viewRequest(prepared, 64));
    return prepared;
  }

  async renderPixelsFor(sidecar: Sidecar, longEdge = 512) {
    const prepared = await this.prepareRender(sidecar, await this.prepareFor(sidecar));
    const reply = await this.engine!.request('render_view', viewRequest(prepared, longEdge));
    const result = reply.result as unknown as RenderViewResult;
    const width = result.image?.width ?? 0;
    const height = result.image?.height ?? 0;
    const format = result.image?.format === 'rgba16' ? 'rgba16' : 'rgba8';
    const rowBytes = result.image?.row_bytes;
    const buffer: PixelBufferLike = {
      width,
      height,
      format,
      rowBytes,
      data: new Uint8Array(reply.payload),
    };
    const analytics = analyzePixels(buffer, { maxSamples: 8192 });
    return { result, analytics, buffer, prepared };
  }

  applyValidatedPatch(baseSidecar: Sidecar, patch: unknown): { leaves: string[]; next: Sidecar } {
    const leaves = validate(patch, this.catalog!);
    const has = (prefix: string) => leaves.some((k) => k === prefix || k.startsWith(prefix + '.'));
    const want = merge(document(baseSidecar), patch);
    // A parametric slider patch must move pixels, not just the UI record: the
    // four values are the slider state and `curves.luma.points` is what the
    // host actually samples, so derive it exactly as decode and the panel do.
    // All-zero sliders keep the stored points (the manual-curve state).
    want.adjustments = syncParametric(want.adjustments);
    const p = want.params;
    const filmPin = p.filmStock === baseSidecar.params.filmStock ? baseSidecar.packs?.film : undefined;
    const printPin = p.printStock === baseSidecar.params.printStock ? baseSidecar.packs?.print : undefined;
    const frameCatalog = catalogForRecipe(this.catalog!, p, { film: filmPin, print: printPin });
    if (frameCatalog.isPositive(p.filmStock) && (has('params.printStock') || (has('params.scanFilm') && !p.scanFilm))) {
      throw new Refused('Slide films are scanned and take no paper.');
    }
    if (has('params.printStock') && !frameCatalog.canPrint(p.filmStock, p.printStock)) {
      throw new Refused('Film and paper emulsion types must match.');
    }
    for (const [active, supported, label] of [
      [p.filmEdge.active, this.gate.overscan, 'Film Edge'],
      [p.dateBack.active, this.gate.dateImprint, 'Date Back'],
      [p.digitalIntermediate, this.gate.digitalIntermediate, 'Digital Intermediate'],
    ] as const) {
      if (active && !supported) throw new Refused(`${label} is unavailable in this engine.`);
    }
    if (has('decode') && !isRawPath(this.path)) {
      throw new Refused('Decode edits need a RAW photograph; pair-hole decode edits use the app.');
    }
    if (has('geometry.crop') && (want.geometry.crop.width <= 0.01 || want.geometry.crop.height <= 0.01)) {
      throw new Refused('Crop must exceed1% on both sides.');
    }
    if (has('params.filmStock') && !filmPin) {
      p.scanFilm = frameCatalog.isPositive(p.filmStock);
      if (!has('params.printStock')) p.printStock = frameCatalog.stock(p.filmStock)?.targetPrint ?? p.printStock;
    }
    if (has('params.filmFrame') || has('params.filmSide')) {
      const f = filmFrameNamed(p.filmFrame);
      if (f.id !== 'Custom') p.sideLengthMM = p.filmSide === 'short' ? f.short : f.long;
    }
    if (has('params.sideLengthMM')) p.filmFrame = 'Custom';
    if (has('params.decodeCurve')) p.decodeCurveText = encodeSceneCurve(curveTables(p.decodeCurve));
    if ((has('decode.temperature') || has('decode.tint')) && !has('decode.whiteBalance')) {
      want.decode.whiteBalance = 'Custom';
    } else if (has('decode.whiteBalance') && !has('decode.temperature')) {
      const k = WB_KELVIN[want.decode.whiteBalance as keyof typeof WB_KELVIN];
      if (k) want.decode.temperature = k;
    }
    want.params = normalizeStockPair(p, frameCatalog);
    if (has('geometry')) {
      if (has('geometry.crop')) {
        want.geometry.intendedSize = { width: want.geometry.crop.width, height: want.geometry.crop.height };
      }
      want.geometry = fitted(want.geometry, this.info);
    }
    if (edgeEffective(want.params.filmEdge, this.gate)) {
      want.geometry = gateFramed(want.geometry, want.params.filmEdge, this.info);
    }
    const nextNoFilm = has('noFilm')
      ? want.noFilm
      : has('params.filmStock')
        ? false
        : baseSidecar.noFilm;
    if (nextNoFilm && (this.pair || isPairPath(this.path) || want.params.filmEdge.pair)) {
      throw new Refused('Disabling film simulation is unavailable for half-frame pairs.');
    }
    if (nextNoFilm && !this.gate.noFilm) {
      throw new Refused('This engine cannot run without film simulation.');
    }
    const chosen = packRefsFor(want.params, this.catalog!);
    const film = filmPin ?? (has('params.filmStock') ? chosen?.film : undefined);
    const printChanged = want.params.printStock !== baseSidecar.params.printStock;
    const print = printChanged ? chosen?.print : printPin ?? (has('params.printStock') ? chosen?.print : undefined);
    const packs = { ...baseSidecar.packs };
    if (film) packs.film = film;
    else delete packs.film;
    if (print) packs.print = print;
    else delete packs.print;
    if (want.border !== (baseSidecar.border ?? '')) delete packs.border;
    const next: Sidecar = {
      ...baseSidecar,
      params: want.params,
      adjustments: want.adjustments,
      geometry: want.geometry,
      decode: want.decode,
      noFilm: nextNoFilm,
      packs: Object.keys(packs).length ? packs : undefined,
      border: want.border ? want.border : undefined,
      state: 'stale',
    };
    return { leaves, next };
  }

  async save() {
    if (!canSaveSidecar(this.sidecar, this.hello?.process_versions ?? legacyProcessVersions)) {
      throw new Refused('Unsupported sidecar or photograph process version. Update ClearRoll to save this photograph.');
    }
    await this.files.call('sidecar_save', { path: this.path, value: encodeSidecar(this.sidecar) });
  }

  async edit(patch: unknown) {
    const { leaves, next } = this.applyValidatedPatch(this.sidecar, patch);
    // Sidecar is saved only after the real decoder/pipeline accepts the edit.
    this.sidecar = next;
    await this.develop();
    await this.save();
    return { written: leaves, edit: document(this.sidecar) };
  }

  private async writePreview({ frame, request }: PreparedRender, path: string, longEdge = 1024): Promise<Result> {
    if (resolve(path).toLowerCase() === resolve(this.path).toLowerCase()) {
      throw new Refused('The source photograph cannot be overwritten.');
    }
    await this.engine!.result('export_frame', {
      ...request,
      source_path: this.path,
      pair: frame.pair,
      path,
      format: 'jpeg',
      quality: 92,
      color_space: 'srgb',
      long_edge: longEdge,
      overwrite: false,
    });
    return { body: { preview: path }, preview: path };
  }

  private async compare(args: ToolArgs, preview: PreviewWriter): Promise<Result> {
    const edge = args.long_edge ?? 512;
    const { leaves, next } = this.applyValidatedPatch(this.sidecar, args.patch);
    const baseline = await this.renderPixelsFor(this.sidecar, edge);
    try {
      const candidate = await this.renderPixelsFor(next, edge);
      const body = {
        path: this.path,
        candidateLeaves: leaves,
        baseline: { timings_ms: baseline.result.timings_ms, analytics: baseline.analytics },
        candidate: { timings_ms: candidate.result.timings_ms, analytics: candidate.analytics },
        diff: diffPixels(baseline.buffer, candidate.buffer, { maxSamples: 8192 }),
      };
      if (args.preview === false && !args.output) return { body };
      const p = await preview(candidate.prepared, args.output, args.long_edge);
      return { ...p, body: { ...body, preview: p.preview } };
    } finally {
      // Keep the candidate session until its last render, even when decode or profile roots differ.
      await this.ensureSession(this.sidecar, baseline.prepared.frame);
    }
  }

  async call(name: string, args: ToolArgs): Promise<Result> {
    // A preview belongs to this call until both session restoration and
    // lease release succeed. Only then can the CLI/MCP consumer clean it up.
    let temporary: string | undefined;
    const preview: PreviewWriter = async (prepared, output, edge) => {
      if (output) return this.writePreview(prepared, absolute(output), edge);
      temporary = await mkdtemp(join(tmpdir(), 'clearroll-agent-'));
      return this.writePreview(prepared, join(temporary, 'preview.jpg'), edge);
    };
    try {
      const result = await this.callWithLease(name, args, preview);
      return temporary ? { ...result, temporary } : result;
    } catch (error) {
      if (temporary) await rm(temporary, { recursive: true, force: true });
      throw error;
    }
  }

  private async callWithLease(name: string, args: ToolArgs, preview: PreviewWriter): Promise<Result> {
    if (name.startsWith('live_')) return { body: await this.files.call('live', { name, args }) };
    await this.files.call('begin');
    try {
      if (projectTools.some((tool) => tool.name === name)) {
        return { body: await this.files.call('creative', { name, args }) };
      }
      this.rendering = renderPreferences(await this.files.call('rendering'));
      await this.start();
      this.catalog = this.builtinCatalog ??= this.catalog!;
      const choosesStocks = name === 'get_schema' || name === 'list_stocks' || name === 'edit_image' || name === 'compare_preview';
      if (choosesStocks) await this.refreshProfileStocks();
      this.gate = featureGate(
        this.hello.capabilities?.backend?.unsupported_features,
        this.rendering.diBlueCompensation,
        this.hello.view_options?.includes('no_film'),
      );
      if (name === 'get_schema') {
        return {
          body: {
            version: 2,
            sections: ['params', 'adjustments', 'geometry', 'decode', 'noFilm', 'border'],
            fields: fields(this.catalog!),
            creativeTools: projectTools,
          },
        };
      }
      if (name === 'list_stocks') return { body: { films: this.catalog!.films, papers: this.catalog!.papers } };
      if (name === 'list_recipes') return { body: { recipes: decodeRecipes(await this.files.call('recipes')) } };
      if (name === 'edit_image' || name === 'compare_preview') validate(args.patch, this.catalog!);
      await this.load(args.path!);
      if (!choosesStocks && this.sidecar.packs) await this.refreshProfileStocks();
      let body: unknown;
      if (name === 'describe_image') {
        return {
          body: {
            path: this.path,
            ...this.info,
            state: this.sidecar.state,
            noFilm: this.sidecar.noFilm,
            film: this.sidecar.params.filmStock,
            paper: this.sidecar.params.scanFilm ? null : this.sidecar.params.printStock,
          },
        };
      }
      if (name === 'get_edit') return { body: document(this.sidecar) };
      if (name === 'analyze_image') {
        const edge = args.long_edge ?? 512;
        const { result, analytics } = await this.renderPixelsFor(this.sidecar, edge);
        return {
          body: {
            path: this.path,
            tier: result.tier,
            timings_ms: result.timings_ms,
            analytics,
          },
        };
      }
      if (name === 'compare_preview') return await this.compare(args, preview);
      if (name === 'edit_image') body = await this.edit(args.patch);
      else if (name === 'reset_edit') {
        const defaults = structuredClone(newSidecar());
        this.sidecar = {
          ...this.sidecar,
          params: defaults.params,
          adjustments: defaults.adjustments,
          geometry: defaults.geometry,
          placementNeedsFit: false,
          noFilm: false,
          packs: undefined,
          border: undefined,
          state: 'unprocessed',
        };
        await this.develop();
        await this.save();
        body = { edit: document(this.sidecar) };
      } else if (name === 'process_image') {
        const { request: { profile_roots } } = await this.develop();
        const solved = await this.engine!.result<{ solved_params?: { exposure_compensation_ev?: number } }>('solve', {
          session: this.sid,
          profile_roots,
          target: 'both',
        });
        this.sidecar.params.yFilterShift = 0;
        this.sidecar.params.mFilterShift = 0;
        this.sidecar.state = 'processed';
        if (typeof solved.solved_params?.exposure_compensation_ev === 'number') {
          this.sidecar.solvedEV = solved.solved_params.exposure_compensation_ev;
        }
        await this.develop();
        await this.save();
        body = { info: this.info, state: this.sidecar.state };
      } else if (name === 'measure_latitude' || name === 'place_scene') {
        const { request: { profile_roots } } = await this.develop();
        const settings = structuredClone(this.sidecar.params.sceneLatitude);
        if (name === 'place_scene') {
          settings.highlightPullBack = args.highlight!;
          settings.shadowPullBack = args.shadow!;
        }
        const request = {
          ...latitudeRequest(settings),
          ...(this.pair ? { region: pairFitRegion(this.pair, this.sidecar.params.placementIsRight) } : {}),
        };
        const result: LatitudeReply = await this.engine!.result<LatitudeReply>('scene_latitude', {
          session: this.sid,
          profile_roots,
          request,
        });
        if (name === 'measure_latitude') return { body: result };
        const placed = applyLatitudeFit(settings, result.fit);
        if (!placed) throw new Refused('Scene Placement fit refused: ' + JSON.stringify(result.fit.issues));
        this.sidecar.params.sceneLatitude = placed;
        this.sidecar.placementNeedsFit = false;
        await this.develop();
        await this.save();
        body = result;
      } else if (name === 'preview_image') {
        return await preview(await this.develop(), args.output, args.long_edge);
      } else if (name === 'export_image') {
        const recipes = decodeRecipes(await this.files.call('recipes'));
        const selected = args.recipe ? recipes.find((r) => r.name === args.recipe) : recipes[0];
        if (!selected) throw new Refused('No export recipe with that name');
        await this.develop(selected.format === 'di');
        const recipe: ExportRecipe = structuredClone(selected);
        if (args.folder) {
          recipe.folder = { kind: 'fixed', path: absolute(args.folder) };
          recipe.subfolder = '';
        }
        const written = await exportFrame(recipe, this.frame, this.catalog!, this.hello.methods, {
          tiffOptions: this.hello.tiff_options,
          processVersions: this.hello.process_versions,
          outputFormats: this.hello.output_formats,
        });
        if (written.kind === 'failed') throw new Error(written.message);
        const tracking = written.kind === 'written'
          ? await this.files.call('track_export', { path: this.path, outcome: written, raw: encodeSidecar(this.sidecar) })
            .catch((error: Error) => ({ projectWarning: error.message }))
          : {};
        return { body: { files: written.kind === 'written' ? [written.path] : [], outcome: written, ...tracking as object } };
      } else {
        throw new Refused('Unknown tool: ' + name);
      }
      if (args.preview !== false) {
        const p = await preview(await this.develop());
        return { ...p, body };
      }
      return { body };
    } finally {
      await this.files.call('end');
    }
  }

  async stop() {
    if (this.engine) {
      try {
        await this.engine.result('shutdown');
      } catch {
        /* The child may already have exited. */
      }
      this.engine.stop();
    }
    this.files.stop();
  }
}

export async function removeTemporary(result: Result) {
  if (result.temporary) await rm(result.temporary, { recursive: true, force: true });
}
