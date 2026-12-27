import { missingPackRefsFor } from '@shared/packRefs';
import { isPairPath } from '@shared/pair';
import { digitalIntermediateActive, fullDelta, jsonEqual, LIVE_MUTABLE } from '@shared/params';
import { DEFAULT_PROCESS_VERSION, isKnownProcessVersion, legacyProcessVersions, LINEAR_PROCESS_VERSION } from '@shared/sidecar';
import type { StockCatalog } from '@shared/stocks';
import type { FrameToExport } from './exporter';
import { hostFormat, type ExportRecipe } from './recipes';

type OutputConflict =
  | 'unknown-version' | 'unsupported-version'
  | 'pv2-cineon' | 'pv2-pair' | 'pv2-digital-intermediate' | 'unknown-film-type'
  | 'no-film-cineon' | 'no-film-pair' | 'cineon-local-masks' | 'cineon-export-disabled';

// Keep the same division as ExportPage's proofRecipe. A destination or JPEG
// quality change still matters to the delivery, even with an identical proof.
const proofFields = new Set<keyof ExportRecipe>([
  'format', 'bitDepth', 'colorSpace', 'longEdge', 'instantFrame', 'watermark',
]);

// Compare all shared request fields, including future additions. Only strip
// endpoint-specific fields from the endpoint that owns them.
const proofOnly = new Set(['display', 'proof_long_edge', 'generation']);
const fileOnly = new Set(['path', 'overwrite', 'quality', 'tiff_compression', 'embed_preview']);
// These fields are independent of catalog metadata. A late balance result
// could clear the same manual filters in both requests.
const confirmedParams = ['film_stock', 'print_stock', ...LIVE_MUTABLE];
type RequestFields = Record<string, unknown>;

function sharedFields(request: RequestFields, exclude: ReadonlySet<string>) {
  return Object.fromEntries(Object.entries(request).filter(([key]) =>
    key !== 'session' && key !== 'progress_id' && key !== 'format' && !exclude.has(key)));
}

function changedKeys<T extends object>(before: T, after: T) {
  const keys = new Set([...Object.keys(before), ...Object.keys(after)] as (keyof T)[]);
  return [...keys].filter(key => {
    const a = before[key], b = after[key];
    // Optional keys may be present with undefined values. Check both sets
    // of nested keys so replacing one of those keys can't hide a new value.
    return !jsonEqual(a, b) || !jsonEqual(b, a);
  });
}

/** One in-memory comparison point per prepared frame. Never refresh a queued
 * snapshot in place. Capture the new settings separately for re-confirmation. */
export class OutputSnapshot {
  readonly #frame: Omit<FrameToExport, 'session'>;
  readonly #recipe: Omit<ExportRecipe, 'id' | 'name'>;
  readonly #fileFormat: ReturnType<typeof hostFormat>;

  constructor(frame: FrameToExport, recipe: ExportRecipe) {
    // A worker opens a private session. Its ID is not part of the photograph.
    const { session: _session, processVersion = DEFAULT_PROCESS_VERSION, ...settings } = frame;
    const { id: _id, name: _name, tiffCompression = 'none', embedsPreview = false, ...output } = recipe;
    this.#frame = structuredClone({ ...settings, processVersion });
    this.#recipe = structuredClone({ ...output, tiffCompression, embedsPreview });
    this.#fileFormat = hostFormat(recipe);
  }

  /** Compare the JSON payloads at the proof and file endpoints. Recheck the
   * confirmed identity and output target even if both requests drift together.
   * Transport IDs, filename resolution and pixel equality are out of scope. */
  requestDifferences(proof: RequestFields, method: 'export_frame' | 'export_cineon', file: RequestFields) {
    const diff = new Set(changedKeys(sharedFields(proof, proofOnly), sharedFields(file, fileOnly)));
    const frame = this.#frame, recipe = this.#recipe;
    const cineon = recipe.format === 'di';
    const confirmed = fullDelta(frame.params, frame.gate);
    if (method !== (cineon ? 'export_cineon' : 'export_frame')) diff.add('method');
    if (proof.format !== (cineon ? 'di' : this.#fileFormat) || file.format !== this.#fileFormat) diff.add('format');
    for (const request of [proof, file]) {
      if (request.source_path !== frame.path) diff.add('source_path');
      if (request.process_version !== frame.processVersion) diff.add('process_version');
      const params = request.params as RequestFields | undefined;
      if (confirmedParams.some(key => params?.[key] !== confirmed[key])) diff.add('params');
      if ((request.no_film ?? false) !== frame.noFilm) diff.add('no_film');
      if (request.color_space !== recipe.colorSpace) diff.add('color_space');
      if (request.long_edge !== (cineon ? 0 : recipe.longEdge)) diff.add('long_edge');
    }
    // A stale TIFF option can make the host reject an otherwise valid JPEG.
    const tiff = recipe.format === 'tiff';
    if (file.quality !== (recipe.format === 'jpeg' ? recipe.quality : undefined)) diff.add('quality');
    if (file.tiff_compression !== (cineon || tiff ? recipe.tiffCompression : undefined)) diff.add('tiff_compression');
    if (file.embed_preview !== (tiff ? recipe.embedsPreview : undefined)) diff.add('embed_preview');
    return [...diff].sort();
  }

  /** Compare inputs, not rendered pixels. Report only field names. */
  changesSince(previous: OutputSnapshot) {
    const recipe = changedKeys(previous.#recipe, this.#recipe);
    return {
      frame: changedKeys(previous.#frame, this.#frame),
      proof: recipe.filter(key => proofFields.has(key)),
      exportOnly: recipe.filter(key => !proofFields.has(key)),
    };
  }

  /** Check this snapshot against the receiving host's advertised versions.
   * This covers known recipe conflicts, not file, pack or device availability. */
  conflicts(catalog: StockCatalog, processVersions: readonly number[] = legacyProcessVersions): OutputConflict[] {
    const { path, pair, params, packs, gate, noFilm, adjustments, processVersion } = this.#frame;
    if (!isKnownProcessVersion(processVersion)) return ['unknown-version'];
    const issues: OutputConflict[] = [];
    if (!processVersions.includes(processVersion)) issues.push('unsupported-version');
    const cineon = this.#recipe.format === 'di';
    // exportFrame checks this capability separately from the proof method.
    if (cineon && !gate.digitalIntermediate) issues.push('cineon-export-disabled');
    if (cineon && adjustments.local?.length) issues.push('cineon-local-masks');
    if (noFilm && cineon) issues.push('no-film-cineon');
    if (noFilm && (pair || isPairPath(path) || params.filmEdge.pair)) issues.push('no-film-pair');

    if (processVersion === LINEAR_PROCESS_VERSION) {
      if (cineon) issues.push('pv2-cineon');
      // fullDelta sends overscan_pair independently of overscan_active.
      if (pair || (gate.overscan && params.filmEdge.pair)) issues.push('pv2-pair');
      if (!noFilm && gate.digitalIntermediate && params.digitalIntermediate && !params.scanFilm) {
        const film = catalog.stock(params.filmStock);
        const mismatch = missingPackRefsFor({ film: packs?.film }, params, catalog).length > 0;
        if (mismatch || film?.stage !== 'filming' || (film.type !== 'positive' && film.type !== 'negative')) {
          issues.push('unknown-film-type');
        } else if (digitalIntermediateActive(params, film.type === 'positive')) {
          issues.push('pv2-digital-intermediate');
        }
      }
    }
    return issues;
  }
}
