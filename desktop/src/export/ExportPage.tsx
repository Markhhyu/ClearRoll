import { instantFrameFamily } from '@shared/instantFrame';
import { DEFAULT_PROCESS_VERSION, hasUnsupportedProcessVersion, legacyProcessVersions } from '@shared/sidecar';
import { useFramePaperStyle } from '../state/borders';
// ExportPage.tsx — the export page (`Export/ExportPage.swift`, drawn to
// `reference_layout/Export_Page`): recipes on the left, the frame in the
// middle, the batch (the picked frames) on the right.
//
// The batch freezes settings before its first export and leaves the editor
// on the same photograph. The host opens private frames one at a time.

import { Suspense, lazy, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Checkbox, NumberField, PillMenu, ScrubSlider, Section } from '../controls/controls';
import { t } from '../i18n';
import { platform, baseName, joinPath } from '../platform';
import { canQuickExportCurrent, hasPendingEdits, sessionStore, setPages, useSession } from '../state/session';
import { libraryStore, useLibrary } from '../state/library';
import { allowEditorBatch, useFlow } from '../state/photoFlow';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { settingsStore, useSettings } from '../state/settings';
import { hostPort } from '../ports/host';
import type { ProofReply } from '../ports/exportHost';
import { hostMessage } from '../i18n/hostMessages';
import { Thumb } from '../windows/Filmstrip';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { isPairPath } from '@shared/pair';
import { paintOutput } from '../image/colorSpace';
import {
  type ExportRecipe, type NameToken, type WatermarkFont, DEFAULT_RECIPES, NAME_TOKENS, EXPORT_SPACES,
  decodeRecipes, editRecipe, extensionOf, recipeList, recipeSummary, workingCopySource,
} from './recipes';
import { checkTarget, pathKey, type UnconfirmedExport } from './exportDelivery';
import { projectExports } from './projectExports';
import { dismissReminder, ExportRecovery, loadReminders, reminderLimit, type Reminder } from './exportRecovery';
import {
  captureExportFrames, diMaskRefusal, exportCube, exportFrame, ExportTargets, renderProof, hostWrites,
  missingBorderMessage, outputFor, pv2OutputRefusal, targetFor, type ExportJob, type ExportOutcome, type FrameToExport,
} from './exporter';
import { trackBatch, progressPercent, type ExportProgress } from './batchProgress';
import { runBatch } from './batchRunner';
import { BatchReceiptDialog, summarizeBatch, type BatchReceipt, type ReceiptRow } from './BatchReceipt';
import { packPort, type PackPreset } from '../ports/packs';
import { packedExportRecipe, packedWatermark } from './packRecipes';
const CollageDialog = lazy(() => import('./CollageDialog').then((m) => ({ default: m.CollageDialog })));
import { instantCaptionSettings } from './captionSettings';
import { poolPort } from '../ports/pool';
import './exportReview.css';

type ExportLogItem = {
  name: string;
  outcome: ExportOutcome;
  source?: string;
  recipeSnapshot?: string;
  refreshPath?: string;
  reminderId?: string;
};

function outcomeText(outcome: ExportOutcome) {
  switch (outcome.kind) {
    case 'written': return '→ ' + outcome.path;
    case 'skipped': return t(outcome.reserved ? 'exportPage.skippedReserved' : 'exportPage.skippedExists', { path: outcome.path });
    case 'cancelled': return t('exportPage.cancelled');
    case 'unconfirmed': return outcome.message;
    case 'failed': return hostMessage(outcome.message);
  }
}

const TOKEN_LABEL: Record<NameToken, () => string> = {
  originalName: () => t('exportPage.orgName'),
  filmStock: () => t('sectionFilm'),
  printStock: () => t('exportPage.print'),
  date: () => t('dateDate'),
};

const STAGE_LABEL: Record<string, () => string> = {
  render: () => t('exportPage.rendering'),
  transform: () => t('exportPage.encoding'),
  encode: () => t('exportPage.encoding'),
  retouch: () => t('exportPage.retouch'),
  retouch_smart: () => t('exportPage.smartRemoval'),
};

function ProgressText({ progress: p }: { progress: ExportProgress }) {
  const [now, tick] = useState(() => performance.now());
  const frame = p.current;
  const job = frame?.id;
  useEffect(() => {
    if (!job) return;
    const timer = setInterval(() => tick(performance.now()), 1000);
    return () => clearInterval(timer);
  }, [job]);
  const base = t('exportPage.ofProcessed', { done: p.done, total: p.total });
  if (p.stopped) return <>{base} · {t('exportPage.stopped')}</>;
  if (!frame) return <>{base}</>;
  const { name, stage, fraction, started } = frame;
  const label = (stage && STAGE_LABEL[stage]?.()) || t('exportPage.exporting');
  const percent = fraction > 0 && fraction < 1 ? ' ' + Math.min(99, Math.round(fraction * 100)) + '%' : '';
  const seconds = Math.floor((now - started) / 1000);
  return <>{base} · {label}{percent}{seconds > 0 && ' · ' + t('exportPage.elapsed', { seconds })} · {name}</>;
}

async function loadRecipes(): Promise<ExportRecipe[]> {
  try {
    return decodeRecipes(await platform().storeRead('Export', 'recipes.json'));
  } catch {
    return DEFAULT_RECIPES;
  }
}

// Keep only the text from the frozen frame. A pending receipt can outlive
// both the active variant and the last batch shown in the results dialog.
function recipeSnapshot(recipe: ExportRecipe, frame: FrameToExport) {
  const film = frame.noFilm ? t('history.filmSimulationOff') :
    recipe.format === 'di' ? frame.params.filmStock :
    [frame.params.filmStock, frame.params.scanFilm ? t('history.scanFilm') : frame.params.printStock].join(' · ');
  // Cineon bypasses post-development grading, even if the editor has it enabled.
  const { enabled, exposure, shadows } = frame.adjustments;
  const grade = recipe.format === 'di' ? [] : [[
    t('gradeTab.outputExposureEv'), enabled ? exposure : t('syncPreview.off'),
    t('exposureShadows'), enabled ? shadows : t('syncPreview.off'),
  ].join(' · ')];
  return [
    [frame.variant?.name || frame.variant?.id, 'PV' + (frame.processVersion ?? DEFAULT_PROCESS_VERSION), film].join(' · '),
    ...grade,
    recipe.name + ' · ' + recipeSummary(recipe),
  ].join('\n');
}

function refreshSummary(recipe: ExportRecipe, frame: FrameToExport, destination: string) {
  const policy = recipe.existing === 'overwrite' ? t('exportPage.overwrite')
    : recipe.existing === 'skip' ? t('exportPage.keepSkip') : t('exportPage.addANumber');
  return [
    frame.path,
    recipeSnapshot(recipe, frame),
    destination,
    t('exportPage.existingFile') + ' · ' + policy,
  ].join('\n');
}

export function ExportPage({ editorVisible = true }: { editorVisible?: boolean }) {
  const [lastRecipe, setLastRecipe] = useState<ExportRecipe | null>(null);
  const savedLastId = useRef<unknown>(null);
  const [scope, setScope] = useState<'current' | 'selected'>('selected');
  const conflict = useSession(s => s.externalEditConflict);
  const pendingEdits = useSession(s => s.exportOpen && hasPendingEdits());
  const [notice, setNotice] = useState<{ message: string; path?: string } | null>(null);
  const fromEditor = useRef(false);
  const open = useSession((s) => s.exportOpen);
  const instantCaptionOn = useSettings((s) => s.instantCaption);
  const instantCaptionText = useSettings((s) => s.instantCaptionText);
  const instantCaptionDate = useSettings((s) => s.instantCaptionDate);
  const instantCaptionFilm = useSettings((s) => s.instantCaptionFilm);
  const instantCaptionShutter = useSettings((s) => s.instantCaptionShutter);
  const instantCaptionAperture = useSettings((s) => s.instantCaptionAperture);
  const instantCaptionIso = useSettings((s) => s.instantCaptionIso);
  const instantCaptionDateStyle = useSettings((s) => s.instantCaptionDateStyle);
  const instantDevelopment = useSettings((s) => s.instantDevelopment);
  const instantGloss = useSettings((s) => s.instantGloss);
  const instantPaper = useSettings((s) => s.instantPaper);
  const editorPicks = useSession((s) => s.picked);
  const filter = useFlow(s => s.filter);
  const source = useFlow(s => s.source);
  const entries = useLibrary(s => s.catalog.entries);
  // The single-photo control and proof both refer to the current frame.
  // A review group or a hidden pick must never enable the old batch list.
  const picked = useMemo(() => editorPicks.length > 1 && allowEditorBatch(editorPicks, filter, source, entries)
    ? editorPicks : [], [editorPicks, filter, source, entries]);
  const selection = useSession((s) => s.selection);
  const batch = useSession((s) => s.batchExporting);
  const catalog = useSession((s) => s.catalog);
  const hello = useSession((s) => s.hello);
  const supportsPng16 = hello?.output_formats?.includes('png16') === true;
  // An older host ignores `paper`; send the stock paper rather than pretending
  // the chosen border reached the file.
  const paper = hello?.frame_options?.includes('instant-paper') ? instantPaper : 'auto';
  const sidecar = useSession((s) => s.sidecar);
  const { params, geometry } = sidecar;
  const pinnedBorder = sidecar.packs?.border;
  const cardPaper = useFramePaperStyle(sidecar.border ?? (pinnedBorder ? undefined : paper), pinnedBorder);
  const engineSession = useSession((s) => s.engineSession);
  const developing = useSession((s) => s.developing || s.redecoding || s.nativeSizePending);
  const display = useSession((s) => s.displaySpace);
  const metadata = useSession((s) => s.metadata);
  const pair = useSession((s) => s.pair);
  const pairInfo = useSession((s) => s.pairInfo);
  const gate = useSession((s) => s.gate);
  const native = useSession((s) => s.nativeSize);
  const saved = useSession((s) => s.savedGeometry);
  const [proofResult, setProofResult] = useState<{ path: string; format: ExportRecipe['format']; noFilm: boolean; image: ProofReply } | null>(null);
  const [proofStatus, setProofStatus] = useState('');
  const [proofBusy, setProofBusy] = useState(false);
  const [proofEdge, setProofEdge] = useState(2048);
  const proofGeneration = useRef(0);
  const [recipes, setRecipes] = useState<ExportRecipe[]>(DEFAULT_RECIPES);
  const [recipesReady, setRecipesReady] = useState(false);
  const [packRecipes, setPackRecipes] = useState<PackPreset[]>([]);
  const [packWatermarks, setPackWatermarks] = useState<PackPreset[]>([]);
  const [current, setCurrent] = useState(0);
  const [receipt, setReceipt] = useState<BatchReceipt | null>(null);
  const [showReceipt, setShowReceipt] = useState(false);
  const [log, setLog] = useState<ExportLogItem[]>([]);
  const [reminders, setReminders] = useState<Reminder[]>([]);
  const [reviewing, setReviewing] = useState(false);
  // Only a fresh batch replaces its reservations. A retry after editing a
  // refused photo must keep the original inputs and every claimed destination.
  const reservations = useRef<ExportTargets | null>(null);
  const [progress, setProgress] = useState<ExportProgress | null>(null);
  // Keep the dialog's count, cached proofs and rebuilds on the same selection.
  const [collageFrames, setCollageFrames] = useState<readonly string[] | null>(null);
  const [sample, setSample] = useState('');
  const stop = useRef(false);
  const batchAbort = useRef<AbortController | null>(null);
  const active = useRef<ExportJob | null>(null);
  /** One job per pool lane so Stop reaches every worker, not only the
   * interactive host's current job. */
  const laneJobs = useRef(new Map<number, ExportJob>());
  const laneCount = useRef(0);
  const proof = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    if (batch || reviewing) return;
    let live = true;
    void loadReminders().then(rows => { if (live) setReminders(rows); })
      .catch(() => { if (live) setNotice({ message: t('exportPage.reviewUnavailable') }); });
    return () => { live = false; };
  }, [open, batch, reviewing]);

  useEffect(() => {
    let live = true;
    setRecipesReady(false);
    void Promise.all([
      loadRecipes(), platform().storeRead('Export', 'last-used.json').catch(() => null),
    ]).then(([loaded, lastUsed]) => {
      if (!live) return;
      const { recipes: available, last } = recipeList(loaded, lastUsed);
      savedLastId.current = lastUsed;
      setRecipes(available);
      const index = available.findIndex((recipe) => recipe.id === last);
      setLastRecipe(available[index] ?? null);
      setCurrent(Math.max(0, index));
      setRecipesReady(true);
    });
    return () => { live = false; };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    let live = true;
    void packPort().presets().then((items) => { if (live) setPackRecipes(items); })
      .catch(() => { if (live) setPackRecipes([]); });
    void packPort().watermarks().then((items) => { if (live) setPackWatermarks(items); })
      .catch(() => { if (live) setPackWatermarks([]); });
    return () => { live = false; };
  }, [open]);

  // A lost receipt still needs review after quick export or a trip to the
  // editor. Only the original refused row can request a single-photo retry.
  useEffect(() => {
    if (!open) setCollageFrames(null);
    if (!open) { fromEditor.current = false; setScope('selected'); }
    const state = sessionStore.getState();
    if (open && !state.batchExporting) {
      setProgress(null);
      const visible = new Set(state.picked);
      if (state.selection) visible.add(state.selection);
      setLog(rows => rows.filter(row => row.outcome.kind === 'unconfirmed' ||
        (row.refreshPath && visible.has(row.refreshPath))));
    }
  }, [open]);

  const r = recipes[Math.min(current, recipes.length - 1)] ?? DEFAULT_RECIPES[0]!;
  // These are the recipe fields consumed by renderProof. Names, destination,
  // collision policy and lossless packing cannot change its pixels; JPEG
  // compression is deliberately not simulated by the proof service.
  const proofRecipe = useMemo<ExportRecipe>(() => ({ ...DEFAULT_RECIPES[0]!,
    format: r.format, bitDepth: r.bitDepth, colorSpace: r.colorSpace, longEdge: r.longEdge, instantFrame: r.instantFrame,
    watermark: r.watermark,
  }), [r.format, r.bitDepth, r.colorSpace, r.longEdge, r.instantFrame, r.watermark]);
  const supportsWatermarkFont = hello?.frame_options?.includes('watermark-font') ?? false;
  const missingBorder = pinnedBorder && !cardPaper && proofRecipe.instantFrame && proofRecipe.format !== 'di' && proofRecipe.format !== 'exr'
    && !sidecar.noFilm && instantFrameFamily(params.filmStock) ? missingBorderMessage(pinnedBorder) : '';
  const unsupportedProcess = !!selection && hasUnsupportedProcessVersion(sidecar, hello?.process_versions ?? legacyProcessVersions);
  const pv2Refusal = selection ? pv2OutputRefusal(proofRecipe.format, sidecar, catalog, gate, !!pair || isPairPath(selection)) : null;
  const proofNoFilm = proofRecipe.format !== 'di' && sidecar.noFilm === true;
  const maskRefusal = diMaskRefusal(proofRecipe.format, sidecar.adjustments);
  const bypassRefusal = sidecar.noFilm && proofRecipe.format === 'di' ? t('exportPage.enableFilmSimulationBeforeExportingADigital') : !proofNoFilm ? null
    : pair || (selection && isPairPath(selection)) || params.filmEdge.pair
      ? t('exportPage.exportWithoutFilmSimulationIsUnavailableFor')
      : !gate.noFilm
        ? t('exportPage.thisEngineCannotExportWithoutFilmSimulation')
        : null;
  // A pending recipe may keep the same photograph and film mode's last
  // proof. Neither a new photograph nor a bypass toggle inherits old pixels.
  const proofImage = !unsupportedProcess && !pv2Refusal && proofResult?.path === selection && proofResult.noFilm === proofNoFilm ? proofResult.image : null;
  const importedRecipes = packRecipes.flatMap((entry) => {
    const recipe = packedExportRecipe(entry);
    return recipe ? [{ key: `${entry.pack.id}@${entry.pack.version}`, recipe }] : [];
  });
  const watermarkTemplates = packWatermarks.flatMap((entry) => {
    const settings = packedWatermark(entry);
    return settings ? [{ key: `${entry.pack.id}@${entry.pack.version}`, name: entry.pack.name || entry.pack.id, settings }] : [];
  });
  const remember = async (recipe: ExportRecipe) => {
    setLastRecipe(recipe);
    savedLastId.current = recipe.id;
    await platform().storeWrite('Export', 'last-used.json', recipe.id).catch(() => {});
  };
  const save = (next: ExportRecipe[], replacement?: ExportRecipe) => {
    if (next === recipes) return;
    setRecipes(next);
    void platform().storeWrite('Export', 'recipes.json', next).catch(() => {});
    // When the next explicit edit saves the compacted list, keep Quick Export
    // pointing at the surviving equivalent instead of a removed ID.
    const last = lastRecipe && (next.find((item) => item.id === lastRecipe.id) ?? replacement);
    if (last && savedLastId.current !== last.id) void remember(last);
  };
  const edit = (patch: Partial<ExportRecipe>) => {
    const next = editRecipe(recipes, current, patch);
    save(next.recipes, r.id === lastRecipe?.id ? next.recipes[next.current] : undefined);
    setCurrent(next.current);
  };

  useEffect(() => {
    if (!selection) return;
    void targetFor(r, { path: selection, params }, catalog).then((x) => setSample(`${x.base}.${extensionOf(r)}`));
  }, [r, selection, params, catalog]);

  useLayoutEffect(() => {
    const c = proof.current;
    if (c && proofImage) paintOutput(c, proofImage);
  }, [proofImage, open]);

  useEffect(() => {
    const pane = proof.current?.parentElement;
    if (!open || !pane || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => {
      if (!entry) return;
      const edge = Math.max(entry.contentRect.width, entry.contentRect.height) * (window.devicePixelRatio || 1);
      if (edge > 0) setProofEdge(Math.max(1, Math.min(4096, Math.ceil(edge))));
    });
    observer.observe(pane);
    return () => observer.disconnect();
  }, [open]);

  useEffect(() => {
    const generation = ++proofGeneration.current;
    setProofResult((previous) => open && previous?.path === selection && previous.noFilm === proofNoFilm ? previous : null);
    setProofBusy(false);
    if (unsupportedProcess && open) {
      setProofResult(null); setProofStatus(t('recipePrep.unsupportedPhotographProcessVersion')); return;
    }
    if (bypassRefusal || maskRefusal || pv2Refusal || missingBorder) {
      setProofResult(null); setProofStatus(bypassRefusal ?? maskRefusal ?? pv2Refusal ?? missingBorder); return;
    }
    if (!open || !selection || batch || developing || !engineSession) {
      setProofStatus(open && selection ? t('exportPage.waitingForTheImage') : '');
      return;
    }
    if (!hello?.methods?.includes('render_proof') || (proofRecipe.format === 'di' && !hello.methods.includes('export_cineon'))) {
      setProofResult(null);
      setProofStatus(proofRecipe.format === 'di'
        ? t('exportPage.digitalIntermediateProofingIsUnavailable')
        : t('exportPage.updateTheEngineToUseExportSoft'));
      return;
    }
    let obsolete = false;
    let job: ExportJob | null = null;
    const selected = { path: selection, session: engineSession, sidecar: structuredClone(sidecar), native: native ?? undefined, metadata, pair, pairInfo };
    const recipe = structuredClone(proofRecipe);
    setProofBusy(true);
    setProofStatus('');
    const timer = setTimeout(() => {
      void (async () => {
        try {
          const [item] = await captureExportFrames([selection], selected, catalog, gate,
            settingsStore.getState().recalculateEffectsAfterCrop, () => obsolete, settingsStore.getState(),
            instantCaptionSettings(),
            { development: settingsStore.getState().instantDevelopment, gloss: settingsStore.getState().instantGloss, paper });
          if (obsolete || !item) return;
          if ('error' in item) throw new Error(item.error);
          const result = await renderProof(recipe, item.frame, catalog, hello.methods, display ?? 'srgb', proofEdge, generation,
            { processVersions: hello.process_versions, outputFormats: hello.output_formats, frameOptions: hello.frame_options,
              cancelled: () => obsolete, active: (value) => { job = value; } });
          if (!obsolete && generation === proofGeneration.current && result) {
            setProofResult({ path: selection, format: recipe.format, noFilm: proofNoFilm, image: result });
            setProofBusy(false); setProofStatus('');
          }
        } catch (e) {
          if (!obsolete) { setProofResult(null); setProofBusy(false); setProofStatus(e instanceof Error ? e.message : String(e)); }
        }
      })();
    }, 200);
    return () => {
      obsolete = true; clearTimeout(timer);
      if (job) void hostPort().cancel(job.session, job.progressId).catch(() => {});
    };
  }, [open, selection, batch, developing, engineSession, sidecar, native, metadata, pair, pairInfo, proofRecipe, proofNoFilm, unsupportedProcess, pv2Refusal, bypassRefusal, maskRefusal, missingBorder, cardPaper, hello, catalog, gate, display, proofEdge, instantCaptionOn, instantCaptionText, instantCaptionDate, instantCaptionFilm, instantCaptionShutter, instantCaptionAperture, instantCaptionIso, instantCaptionDateStyle, instantDevelopment, instantGloss, paper]);

  const frames = useMemo(() => scope === 'selected' && picked.length ? picked : selection ? [selection] : [], [scope, picked, selection]);
  const framePaths = useMemo(() => new Set(frames), [frames]);
  const pending = log.filter((row): row is ExportLogItem & { source: string; outcome: UnconfirmedExport } =>
    row.source !== undefined && row.outcome.kind === 'unconfirmed');
  const restored = reminders.filter(item => !pending.some(row => row.reminderId === item.id));
  const reviewCount = pending.length + restored.length;
  const pendingSources = new Set([...pending, ...restored].map(row => pathKey(row.source)));
  const needsReview = (paths: readonly string[]) => pendingSources.size > 0 && paths.some(path => pendingSources.has(pathKey(path)));
  const writesEdits = hostWrites(hello?.methods as string[] | undefined);
  const spaceSupported = ['sRGB', 'display-p3', 'prophoto'].includes(r.colorSpace) || !!hello?.export_spaces?.includes(r.colorSpace);
  const supported = r.format === 'di' ? gate.digitalIntermediate && !!hello?.methods?.includes('export_cineon') : writesEdits && spaceSupported;
  const size = native ? outputFor(r, geometry, native) : null;
  // A mixed batch reports each unsupported photo separately and continues.
  const canExport = (paths: readonly string[]) => supported && (!bypassRefusal || !!pv2Refusal) &&
    !((unsupportedProcess || maskRefusal || pv2Refusal) && paths.length === 1 && paths[0] === selection);
  const proofMessage = proofBusy
    ? proofImage ? t('exportPage.updatingExportProof') : t('exportPage.preparingExportProof')
    : proofStatus;

  const run = async (paths = [...frames], refresh?: ExportLogItem) => {
    if (!recipesReady || !paths.length || sessionStore.getState().batchExporting) return;
    if (reviewing || needsReview(paths)) return;
    const retryTargets = refresh && reservations.current;
    if (refresh && (!supported || !retryTargets || !log.includes(refresh) || !refresh.refreshPath ||
        paths.length !== 1 || paths[0] !== refresh.refreshPath || !framePaths.has(refresh.refreshPath))) return;
    // This snapshot includes unsaved edits to the selected photo. No later
    // state read supplies parameters to an already-started batch.
    const state = sessionStore.getState();
    if (state.selection !== selection) return;
    if (paths.length !== 1 || paths[0] !== selection) {
      if (state.picked !== picked || !allowEditorBatch(picked, undefined, undefined, libraryStore.getState().catalog.entries)) return;
    }
    const recipe = structuredClone(r);
    setNotice(null);
    const methods = state.hello?.methods ? [...state.hello.methods] : undefined;
    const processVersions = [...(state.hello?.process_versions ?? legacyProcessVersions)];
    const selected = state.selection ? {
      path: state.selection, sidecar: structuredClone(state.sidecar),
      nativeSizePending: state.nativeSizePending,
      session: !state.developing && !state.redecoding ? state.engineSession ?? undefined : undefined,
      native: state.nativeSize ?? undefined, dateTaken: state.metadata?.datetime_original, metadata: state.metadata,
      pair: state.pair, pairInfo: state.pairInfo,
    } : null;
    stop.current = false;
    const controller = new AbortController();
    batchAbort.current = controller;
    if (!refresh) setLog(rows => rows.filter(row => row.outcome.kind === 'unconfirmed'));
    const tracker = trackBatch(paths.length, setProgress);
    sessionStore.setState({ batchExporting: true });
    const outputs = projectExports();
    let projectWarning = '';
    const recovery = new ExportRecovery(setReminders);
    const desktop = platform().kind === 'tauri';
    const protect = desktop && paths.length <= reminderLimit;
    let flushed = false;
    const register = async () => {
      flushed = true;
      if (await outputs.flush() === 'unconfirmed') projectWarning = t('exportPage.projectUnconfirmed');
      return !projectWarning;
    };
    // Snapshot the full selection before preparation. Stop can truncate even
    // the list of prepared frames, and lanes can finish out of order.
    const rows: ReceiptRow[] = paths.map(source => ({ source, outcome: { kind: 'notStarted' } }));
    let batchError = '';
    const batchStarted = performance.now();
    const unsubscribe = hostPort().onEvent?.(tracker.event);
    try {
      if (desktop && !protect) {
        // Keep large exports available without promising restart protection.
        if (!await platform().confirm(t('helpExport'), t('exportPage.largeBatchReview', { count: reminderLimit }), 'warning')) {
          stop.current = true;
          return;
        }
        if (stop.current) return;
      }
      const prepared = await captureExportFrames(paths, selected, state.catalog, state.gate,
        settingsStore.getState().recalculateEffectsAfterCrop, () => stop.current, settingsStore.getState(),
        instantCaptionSettings(),
        { development: settingsStore.getState().instantDevelopment, gloss: settingsStore.getState().instantGloss, paper },
        { format: recipe.format, processVersions });
      const targets = retryTargets ?? new ExportTargets(prepared,
        log.flatMap(row => row.outcome.kind === 'unconfirmed' ? [row.outcome.path] : []));
      if (retryTargets) retryTargets.protectInputs(prepared);
      reservations.current = targets;
      if (refresh) {
        const item = prepared[0];
        if (!item || stop.current) return;
        if ('frame' in item) {
          // Freeze the fallback date too, in case confirmation crosses midnight.
          const frame = Number.isFinite(Date.parse(item.frame.dateTaken ?? '')) ? item.frame
            : { ...item.frame, dateTaken: new Date().toISOString() };
          const { dir, base } = await targetFor(recipe, frame, state.catalog);
          if (stop.current) return;
          const destination = joinPath(dir, base + '.' + extensionOf(recipe));
          if (recipe.existing === 'overwrite') {
            const refusal = targets.has(destination) ? 'exporter.protectedTarget'
              : targets.unreadablePair && await platform().pathExists(destination) ? 'exporter.unknownPairInputs' : null;
            if (stop.current) return;
            if (refusal) {
              await platform().message(t('helpExport'), t(refusal, { path: destination }), 'warning');
              return;
            }
          }
          const message = refreshSummary(recipe, frame, destination);
          const confirmed = await platform().confirm(t('helpExport'), message, 'warning');
          if (!confirmed || stop.current) {
            stop.current = true;
            return;
          }
          prepared[0] = { path: item.path, frame };
        }
      }
      laneCount.current = 0;
      laneJobs.current.clear();
      // One lane per background host; the runner takes the workspace lease,
      // starts the pool, and releases both before it returns.
      const budget = settingsStore.getState();
      const pool = poolPort();
      const items = prepared.map((item, index) => {
        const row = rows[index]!;
        if ('frame' in item) row.recipeSnapshot = recipeSnapshot(recipe, item.frame);
        return { item, row, index };
      });
      const plan = protect && paths.length > 1 ? await Promise.all(items.map(async ({ item, row }) => {
        if ('error' in item) return null;
        const { dir, base } = await targetFor(recipe, item.frame, state.catalog);
        return { source: item.path, recipeSnapshot: row.recipeSnapshot!, path: joinPath(dir, base + '.' + extensionOf(recipe)) };
      })) : [];
      await runBatch({
        items,
        wantedWorkers: budget.renderPoolWorkers || 1,
        signal: controller.signal,
        budget: {
          gpuBudgetGiB: budget.renderGpuBudgetGiB,
          hostBudgetGiB: budget.renderHostBudgetGiB,
          dimensions: ({ item }) => 'error' in item ? 'skip' : item.frame.native ?? null,
          sample: () => methods?.includes('memory_report') ? hostPort().memoryReport(1500) : Promise.resolve({}),
        },
        pool: {
          maxWorkers: pool.maxWorkers,
          available: () => pool.available(),
          ensure: (count) => pool.ensure(count),
          shutdown: () => pool.shutdown(),
          transport: (lane) => pool.exportWorker(lane),
        },
        beginLease: () => recovery.begin(paths, targets, plan, plan.length ? ExportTargets.snapshotInputs(prepared) : undefined),
        endLease: async lease => {
          if (lease === null) return;
          try {
            // Keep the same workspace lock through registration and cleanup.
            if (recovery.active) await recovery.finish(rows, register);
          } finally {
            await platform().workspaceEnd(lease);
          }
        },
        onWorkers: (workers) => {
          laneCount.current = workers;
          platform().log('info', `render pool: ${workers} worker(s) for ${prepared.length} frame(s)`);
        },
        onAdmission: (decision) => platform().log('info', `render pool admission: ${JSON.stringify(decision)}`),
        onPoolError: (e) => platform().log('warn', `render pool unavailable, exporting on the interactive host: ${String(e)}`),
        onShutdownError: (e) => platform().log('error', `render pool shutdown: ${String(e)}`),
        onLeaseError: (e) => platform().log('error', `export lease: ${String(e)}`),
        runOne: async ({ item, row: receiptRow, index }, lane, laneTransport) => {
          if (stop.current) return null;
          receiptRow.outcome = { kind: 'interrupted' };
          const name = baseName(item.path);
          const outcome: ExportOutcome = 'error' in item ? { kind: 'failed', message: item.error }
            : await exportFrame(recipe, item.frame, state.catalog, methods, {
              beforeWrite: protect ? target => recovery.prepare(item.path, receiptRow.recipeSnapshot!, target, index) : undefined,
              processVersions,
              tiffOptions: state.hello?.tiff_options,
              frameOptions: state.hello?.frame_options,
              outputFormats: state.hello?.output_formats,
              cancelled: () => stop.current,
              active: (job) => {
                if (job) tracker.start(lane, name, job.progressId);
                if (laneTransport) {
                  if (job) laneJobs.current.set(lane, job);
                  else laneJobs.current.delete(lane);
                } else {
                  active.current = job;
                }
              },
              transport: laneTransport,
              targets,
            });
          // A later queue error rejects runBatch even if files are on disk.
          receiptRow.outcome = outcome;
          if ('frame' in item) outputs.add(item.frame, outcome);
          if (protect) await recovery.received(index, outcome);
          tracker.settle(lane, outcome.kind === 'cancelled');
          const row = { name, outcome, source: item.path, recipeSnapshot: receiptRow.recipeSnapshot,
            reminderId: recovery.at(index)?.id,
            refreshPath: 'error' in item && (item.incompatible || refresh) ? item.path : undefined };
          setLog((rows) => refresh ? rows.map((entry) => entry === refresh ? row : entry) : [...rows, row]);
          return outcome;
        },
      });
    } catch (e) {
      const reason = e instanceof Error ? e.message : String(e ?? '');
      batchError = [t('exportPage.queueInterrupted'), hostMessage(reason)].filter(Boolean).join(' ');
      setLog(entries => [...entries, { name: t('exportPage.batch'), outcome: { kind: 'failed', message: batchError } }]);
      platform().log('error', `export batch: ${batchError}`);
    } finally {
      unsubscribe?.();
      if (!flushed) await register();
      active.current = null;
      batchAbort.current = null;
      laneJobs.current.clear();
      laneCount.current = 0;
      sessionStore.setState({ batchExporting: false });
      // No stage outlives the batch, whether it finished, failed or was
      // stopped: the bar rests on the frames that were processed.
      tracker.finish(stop.current);
    }
    for (const row of rows) if (row.outcome.kind === 'written') row.projectCheck = outputs.check(row.outcome);
    const report = summarizeBatch(rows, batchError, projectWarning);
    setReceipt(report);
    const counts = report.counts;
    for (const { source, outcome } of rows) {
      if (outcome.kind === 'failed') platform().log('error', `export ${baseName(source)}: ${JSON.stringify(outcome)}`);
    }
    platform().log(
      counts.failed || counts.unconfirmed || batchError ? 'warn' : 'info',
      `export batch finished: total=${rows.length} written=${counts.written} skipped=${counts.skipped} failed=${counts.failed} ` +
      `unconfirmed=${counts.unconfirmed} cancelled=${counts.cancelled} not_started=${counts.notStarted} interrupted=${counts.interrupted} ` +
      `elapsed_ms=${Math.round(performance.now() - batchStarted)}`,
    );
    const outcomes = rows.map(row => row.outcome);
    const written = outcomes.filter((item) => item.kind === 'written');
    const unconfirmed = outcomes.filter((item) => item.kind === 'unconfirmed');
    if (stop.current && !unconfirmed.length && !batchError) {
      if (projectWarning) setNotice({
        message: t('exportPage.exported', { value: written.length }) + ' ' + projectWarning, path: written[0]?.path,
      });
      return;
    }
    const failures = outcomes.filter((item) => item.kind === 'failed');
    const skipped = counts.skipped;
    if (batchError || failures.length || unconfirmed.length) {
      const summary = t('exportPage.writtenSkippedFailed', { value: written.length, skipped, valueNext: failures.length });
      const details = [summary, batchError, failures[0]?.message, projectWarning];
      if (unconfirmed.length) {
        details.push(t('exportPage.unconfirmed', { value: unconfirmed.length }),
          ...unconfirmed.slice(0, 3).map(item => item.message));
      }
      await platform().message(t('exportPage.exportFinished'), details.filter(Boolean).join('\n'), 'warning');
    } else if (written.length || skipped) {
      if (written.length) {
        await remember(recipe);
      }
      const summary = t('exportPage.exported', { value: written.length }) +
        (skipped ? t('exportPage.skipped', { skipped }) : '');
      setNotice({ message: [summary, projectWarning].filter(Boolean).join(' '), path: written[0]?.path });
      if (open && fromEditor.current && !refresh) setPages({ exportOpen: false });
    }
  };

  const dismiss = async (id?: string, row?: ExportLogItem) => {
    if (reviewing || sessionStore.getState().batchExporting) return;
    try {
      if (id) {
        setReviewing(true);
        setReminders(await dismissReminder(id));
      }
      if (row) setLog(rows => rows.filter(entry => entry !== row && (!id || entry.reminderId !== id)));
    } catch {
      setNotice({ message: t('exportPage.reviewUnavailable') });
    } finally {
      setReviewing(false);
    }
  };

  const recheck = async (row: ExportLogItem) => {
    if (row.outcome.kind !== 'unconfirmed') return;
    const outcome = await checkTarget(row.outcome);
    // A check can finish after dismissal or after another check replaced this row.
    setLog(rows => rows.map(entry => entry === row ? { ...row, outcome } : entry));
  };

  const cancel = () => {
    stop.current = true;
    batchAbort.current?.abort();
    const job = active.current;
    if (job) void hostPort().cancel(job.session, job.progressId).catch((e) => platform().log('error', `export cancel: ${String(e)}`));
    // Each pool worker owns its own private frame; the interactive cancel
    // above cannot see them.
    for (const [lane, laneJob] of laneJobs.current) {
      void poolPort().exportWorker(lane).request('cancel', { session: laneJob.session, progress_id: laneJob.progressId })
        .catch((e) => platform().log('error', `export cancel (pool ${lane}): ${String(e)}`));
    }
  };

  const currentLabel = t('exportPage.exportCurrentPhoto');
  const selectedLabel = t('exportPage.exportSelected', { value: picked.length });
  const configure = (next: typeof scope) => {
    fromEditor.current = true;
    setScope(next);
    setPages({ exportOpen: true });
  };
  const quick = (next: typeof scope) => {
    const paths = next === 'selected' ? [...picked] : selection ? [selection] : [];
    if (needsReview(paths) || !lastRecipe || !canExport(paths) || lastRecipe.id !== r.id) { configure(next); return; }
    if (next === 'current' && !canQuickExportCurrent()) {
      setNotice({ message: t('exportPage.checkCurrentPreview') });
      return;
    }
    void run(paths);
  };
  const receiptDialog = receipt && showReceipt && !batch &&
    <BatchReceiptDialog receipt={receipt} onClose={() => setShowReceipt(false)} />;
  const result = notice && <div className="export-notice" role="status">
    {notice.message}
    {notice.path && <button className="btn" onClick={() => void platform().reveal(notice.path!)}>{t('exportPage.openFolder')}</button>}
    <button className="icon-btn" aria-label={t('exportPage.dismiss')} onClick={() => setNotice(null)}>×</button>
  </div>;
  if (!open) {
    if (!editorVisible || !selection) return null;
    const disabled = !recipesReady || (!!pair && (!pairInfo?.left?.available || !pairInfo?.right?.available));
    const destination = r.folder.kind === 'fixed' ? r.folder.path : t('exportPage.besideOriginal');
    const summary = [r.format.toUpperCase(), r.colorSpace, [destination, r.subfolder].filter(Boolean).join('/')].join(' · ');
    return <><div className="quick-export">
      {batch ? <><span role="status">{progress ? <ProgressText progress={progress} /> : t('exportPage.exporting')}</span><button className="btn" onClick={cancel}>{t('exportPage.stop')}</button></> : <>
        {reviewCount > 0
          ? <button className="btn" data-testid="review-exports" onClick={() => configure('selected')}>
              {t('exportPage.reviewPending', { count: reviewCount })}
            </button>
          : lastRecipe && <span className="quick-summary" title={summary}>{summary}</span>}
        <button className="btn" disabled={disabled} onClick={() => quick('current')} data-testid="quick-current">{currentLabel}</button>
        <DropdownMenu.Root><DropdownMenu.Trigger asChild>
          <button className="btn" disabled={disabled && !receipt} aria-label={t('exportPage.exportOptions')}>▾</button>
        </DropdownMenu.Trigger><DropdownMenu.Portal><DropdownMenu.Content className="menu" align="end">
          {picked.length > 1 && <DropdownMenu.Item className="menu-item" disabled={disabled} onSelect={() => quick('selected')}>{selectedLabel}</DropdownMenu.Item>}
          <DropdownMenu.Item className="menu-item" disabled={disabled} onSelect={() => configure('selected')}>{t('exportPage.exportSettings')}</DropdownMenu.Item>
          {receipt && <DropdownMenu.Item className="menu-item" onSelect={() => setShowReceipt(true)}>{t('exportPage.lastExport')}</DropdownMenu.Item>}
        </DropdownMenu.Content></DropdownMenu.Portal></DropdownMenu.Root>
      </>}
    </div>{result}{receiptDialog}</>;
  }
  return (
    <div className="export-page" data-testid="export-page">
      {result}
      {receiptDialog}
      <div className="topbar">
        <span style={{ fontWeight: 700, fontSize: 'var(--fs-rail-title)' }}>{t('helpExport')}</span>
        <span className="bar-status" data-testid="export-status">
          {progress && <ProgressText progress={progress} />}
        </span>
        <span className="pill-menu" style={{ marginRight: 12 }}>
          {picked.length > 1 ? <select aria-label={t('exportPage.exportScope')} value={scope} disabled={batch} onChange={(e) => setScope(e.target.value as typeof scope)}>
            <option value="current">{currentLabel}</option><option value="selected">{selectedLabel}</option>
          </select> : t('exportPage.1Photo')}
        </span>
        {batch ? (
          <button className="btn" onClick={cancel}>
            {t('exportPage.stop')}
          </button>
        ) : (
          <>
            {receipt && <button className="btn" data-testid="last-export" style={{ marginRight: 8 }} onClick={() => setShowReceipt(true)}>
              {t('exportPage.lastExport')}
            </button>}
            <button className="btn" onClick={() => setPages({ exportOpen: false })} style={{ marginRight: 8 }}>
              {t('collageDialog.close')}
            </button>
            <button className="btn primary" disabled={!recipesReady || reviewing || !frames.length || !canExport(frames) || needsReview(frames)} onClick={() => void run()} data-testid="export-run">
              {frames.length > 1 ? selectedLabel : currentLabel}
            </button>
          </>
        )}
      </div>
      {progress && (
        <div className="export-progress" role="progressbar" aria-label={t('exportPage.exportProgress')}
          aria-valuemin={0} aria-valuemax={100} aria-valuenow={progressPercent(progress)} data-testid="export-progress">
          <div className="export-progress-fill" style={{ width: `${progressPercent(progress)}%` }} />
        </div>
      )}
      <div className="export-body">
        <aside className="rail left" style={{ pointerEvents: batch ? 'none' : undefined }}>
          <div className="rail-scroll">
            {reviewCount > 0 && <div className="export-review" data-testid="export-review">
              <strong>{t('exportPage.reviewPending', { count: reviewCount })}</strong>
              <div className="caption">{t('exportPage.reviewHint')}</div>
              {restored.map(item => <div key={item.id} className="export-review-item">
                <div className="caption mono">{item.source}</div>
                <div style={{ whiteSpace: 'pre-line' }}>{item.recipeSnapshot}</div>
                <div role="status">{item.waiting ? t('exportPage.queuedReview') :
                  item.digest ? t('exportPage.receivedReview') : t('exportPage.interruptedReview')}</div>
                {item.digest && <div className="caption mono">{item.digest}</div>}
                <div className="caption mono">{item.path}</div>
                <div className="export-review-actions">
                  <button className="btn" data-testid="reviewed-export" disabled={batch || reviewing}
                    onClick={() => void dismiss(item.id)}>{t('exportPage.reviewed')}</button>
                </div>
              </div>)}
              {pending.map(row => {
                const { outcome } = row;
                return <div key={outcome.path} className="export-review-item">
                  <div className="caption mono">{row.source}</div>
                  {row.recipeSnapshot && <div style={{ whiteSpace: 'pre-line' }}>{row.recipeSnapshot}</div>}
                  <div role="status">{outcome.message}</div>
                  <div className="export-review-actions">
                    <button className="btn" disabled={batch} onClick={() => void recheck(row)}>{t('exportPage.checkAgain')}</button>
                    {(outcome.observation === 'present' || outcome.observation === 'existing') &&
                      <button className="btn" onClick={() => void platform().reveal(outcome.path)}>{t('exportPage.showInFolder')}</button>}
                    <button className="btn" data-testid="reviewed-export" disabled={batch || reviewing}
                      onClick={() => void dismiss(row.reminderId, row)}>{t('exportPage.reviewed')}</button>
                  </div>
                </div>;
              })}
            </div>}
            <Section
              id="exp-recipes"
              title={t('exportPage.exportFormula')}
              menu={[
                { label: t('exportPage.restoreTheBuiltInRecipes'), onSelect: () => { save(DEFAULT_RECIPES); setCurrent(0); } },
                {
                label: t('exportPage.exportThePrintAsACubeLut'),
                  onSelect: () => void exportCube(params.printStock, `${params.printStock}.cube`).catch((e) => platform().message('ClearRoll', String(e), 'error')),
                },
              ]}
            >
              {importedRecipes.length > 0 && (
                <PillMenu label={t('exportPage.packPresets')} value=""
                  options={[{ value: '', label: t('exportPage.copyAPreset') }, ...importedRecipes.map(({ key, recipe }) => ({ value: key, label: recipe.name }))]}
                  onChange={(key) => {
                    const choice = importedRecipes.find((entry) => entry.key === key);
                    if (!choice) return;
                    save([...recipes, { ...choice.recipe, id: `pack-${crypto.randomUUID()}` }]);
                    setCurrent(recipes.length);
                  }} />
              )}
              <div className="recipe-list">
                {recipes.map((x, i) => (
                  <div key={x.id} className={'stock-row' + (i === current ? ' selected' : '')} onClick={() => setCurrent(i)}>
                    <span className="name" title={recipeSummary(x)}>{x.name}</span>
                    {workingCopySource(x) && <span title={t('exportPage.workingCopyHelp')}>{t('exportPage.workingCopy')}</span>}
                  </div>
                ))}
              </div>
              <div className="row" style={{ justifyContent: 'flex-end', gap: 6 }}>
                <button className="icon-btn" title={t('exportPage.addARecipe')} onClick={() => {
                  save([...recipes, { ...r, id: 'r' + Date.now(), name: r.name + ' ' + t('exportPage.copy') }]);
                  setCurrent(recipes.length);
                }}>
                  +
                </button>
                <button className="icon-btn" title={t('exportPage.removeThisRecipe')} disabled={recipes.length <= 1} onClick={() => { save(recipes.filter((_, i) => i !== current)); setCurrent(0); }}>
                  −
                </button>
              </div>
              <div className="row">
                <span className="row-label">{t('exportPage.name')}</span>
                <input className="unit-field" style={{ flex: 1, textAlign: 'left', padding: '0 6px' }} value={r.name} onChange={(e) => edit({ name: e.target.value })} />
              </div>
            </Section>
            <Section id="exp-location" title={t('exportPage.location')}>
              <div className="row">
                <span className="row-label">{t('exportPage.folder')}</span>
                <button
                  className="pill-menu fill"
                  title={r.folder.kind === 'fixed' ? r.folder.path : undefined}
                  onClick={async () => {
                    const p = await platform().pickFolder(t('exportPage.exportTo'));
                    if (p) edit({ folder: { kind: 'fixed', path: p } });
                  }}
                >
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{r.folder.kind === 'fixed' ? r.folder.path : t('exportPage.besideTheOriginal')}</span>
                </button>
                {r.folder.kind === 'fixed' && (
                  <button className="icon-btn" title={t('exportPage.besideTheOriginal')} onClick={() => edit({ folder: { kind: 'besideOriginal' } })}>
                    ×
                  </button>
                )}
              </div>
              <div className="row">
                <span className="row-label">{t('exportPage.subfolder')}</span>
                <input className="unit-field" style={{ flex: 1, textAlign: 'left', padding: '0 6px' }} value={r.subfolder} onChange={(e) => edit({ subfolder: e.target.value.replace(/[\\/:]/g, '-') })} />
              </div>
              <PillMenu
                label={t('exportPage.existingFile')}
                value={r.existing}
                fill
                options={[
                  { value: 'addSuffix', label: t('exportPage.addANumber') },
                  { value: 'overwrite', label: t('exportPage.overwrite') },
                  { value: 'skip', label: t('exportPage.keepSkip') },
                ]}
                onChange={(v) => edit({ existing: v })}
              />
            </Section>
            <Section id="exp-naming" title={t('exportPage.naming')}>
              <div className="row" style={{ flexWrap: 'wrap', gap: 4 }}>
                <span className="row-label">{t('exportPage.format')}</span>
                {r.naming.order.map((tok, i) => (
                  <button
                    key={tok}
                    className={'chip' + (r.naming.tokens.includes(tok) ? ' on' : '')}
                    title={t('exportPage.clickToIncludeAltClickToMove')}
                    onClick={(e) => {
                      if (e.altKey && i > 0) {
                        const order = [...r.naming.order];
                        [order[i - 1], order[i]] = [order[i]!, order[i - 1]!];
                        edit({ naming: { ...r.naming, order } });
                        return;
                      }
                      const on = r.naming.tokens.includes(tok) ? r.naming.tokens.filter((x) => x !== tok) : [...r.naming.tokens, tok];
                      if (on.length) edit({ naming: { ...r.naming, tokens: NAME_TOKENS.filter((x) => on.includes(x)) } });
                    }}
                  >
                    {TOKEN_LABEL[tok]()}
                  </button>
                ))}
              </div>
              <div className="row">
                <span className="row-label">{t('exportPage.sample')}</span>
                <span className="caption" style={{ userSelect: 'text' }} data-testid="export-sample">
                  {sample}
                </span>
              </div>
            </Section>
            <Section id="exp-format" title={t('exportPage.formatAndSize')}>
              <div className="caption" data-testid="recipe-summary">{recipeSummary(r)}</div>
              <div className="row">
                <span className="row-label">{t('exportPage.format')}</span>
                <PillMenu
                  value={r.format}
                  options={[
                    { value: 'jpeg', label: 'JPEG' },
                    { value: 'png', label: 'PNG' },
                    { value: 'webp', label: 'WebP', disabled: !hello?.output_formats?.includes('webp') },
                    { value: 'avif', label: 'AVIF', disabled: !hello?.output_formats?.includes('avif') },
                    { value: 'jxl', label: 'JPEG XL', disabled: !hello?.output_formats?.includes('jxl') },
                    { value: 'exr', label: 'OpenEXR', disabled: !hello?.output_formats?.includes('exr') },
                    { value: 'tiff', label: 'TIFF' },
                    { value: 'di', label: t('exportPage.cineonDiHdr'), disabled: !sessionStore.getState().gate.digitalIntermediate },
                  ]}
                  onChange={(v) => {
                    const depth = v === 'jpeg' || v === 'webp' || (v === 'png' && !supportsPng16) ? 8 : r.bitDepth === 8 ? 8 : 16;
                    const fixedDepth = v === 'exr' ? 32 : v === 'avif' ? 12 : v === 'jxl' ? 16 : undefined;
                    edit({ format: v, bitDepth: fixedDepth ?? depth });
                  }}
                />
                <PillMenu
                  value={r.bitDepth}
                  disabled={r.format === 'jpeg' || r.format === 'webp' || r.format === 'avif' || r.format === 'jxl' || r.format === 'exr' || r.format === 'di' || (r.format === 'png' && !supportsPng16)}
                  reason={r.format === 'png' ? t('exportPage.thisEngineSupports8BitPng') : undefined}
                  options={r.format === 'avif' ? [{ value: 12, label: t('exportPage.12Bit') }]
                    : r.format === 'exr' ? [{ value: 32, label: t('exportPage.32BitFloat') }] : [
                    { value: 8, label: t('exportPage.8Bit') },
                    { value: 16, label: t('exportPage.16Bit') },
                  ]}
                  onChange={(v) => edit({ bitDepth: v })}
                />
              </div>
              <PillMenu
                label={t('exportPage.colorSpace')}
                value={r.colorSpace}
                fill
                disabled={r.format === 'di'}
                options={EXPORT_SPACES}
                onChange={(v) => edit({ colorSpace: v })}
              />
              <ScrubSlider label={t('exportPage.quality')} value={r.quality} range={[10, 100]} zero={92} snap={5} format={(v) => v.toFixed(0)} disabled={r.format !== 'jpeg'} onChange={(v) => edit({ quality: Math.round(v) })} />
              {(r.format === 'tiff' || r.format === 'di') && <>
                <PillMenu label={t('exportPage.compression')} value={r.tiffCompression ?? 'none'}
                  options={[{ value: 'none', label: t('exportPage.none') }, { value: 'lzw', label: t('exportPage.lzwLossless'), disabled: !hello?.tiff_options?.includes('lzw') },
                    { value: 'deflate', label: t('exportPage.deflateLosslessSmaller'), disabled: !hello?.tiff_options?.includes('deflate') }]}
                  onChange={(v) => edit({ tiffCompression: v })} />
                <Checkbox label={t('exportPage.embedPreviewPage')} on={r.format === 'di' || !!r.embedsPreview}
                  disabled={r.format === 'di' || !hello?.tiff_options?.includes('preview-page')}
                  onChange={(v) => edit({ embedsPreview: v })} />
              </>}
              <div className="row">
                <span className="row-label">{t('exportPage.longEdge')}</span>
                <Checkbox on={r.longEdge === 0} label={t('exportPage.originalSize')} onChange={(v) => edit({ longEdge: v ? 0 : 3000 })} />
                <span className="caption">{t('exportPage.original')}</span>
                {r.longEdge > 0 && <NumberField value={r.longEdge} decimals={0} onCommit={(v) => edit({ longEdge: Math.max(16, Math.round(v)) })} />}
                <span className="caption num">{size ? `${size.width} × ${size.height}` : ''}</span>
              </div>
              {r.format !== 'exr' && <>
              <div className="row">
                <span className="row-label">{t('exportPage.card')}</span>
                <Checkbox
                  label={t('exportPage.instantPrintFrame')}
                  on={r.format !== 'di' && !!r.instantFrame}
                  disabled={r.format === 'di' || !hello?.frame_options?.includes('instant-card')}
                  onChange={(v) => edit({ instantFrame: v })}
                />
              </div>
              <div className="caption">
                {!hello?.frame_options?.includes('instant-card')
                  ? t('exportPage.updateTheEngineToWriteInstantPrint')
                  : !hello?.frame_options?.includes('instant-paper')
                  ? t('exportPage.updateTheEngineToWriteAChosen')
                  : t('exportPage.aPolaroidOrInstaxFilmGetsIts')}
              </div>
              {hello?.frame_options?.includes('instant-card') && r.format !== 'di' && r.instantFrame && (
                <div className="caption">
                  {t('exportPage.theProofShowsThePhysicalCardS')}
                </div>
              )}
              </>}
            </Section>
            {r.format !== 'exr' && <Section id="exp-watermark" title={t('exportPage.watermark')}>
              {watermarkTemplates.length > 0 && (
                <PillMenu label={t('exportPage.template')} value=""
                  options={[{ value: '', label: t('exportPage.applyATemplate') }, ...watermarkTemplates.map(({ key, name, settings }) => ({
                    value: key, label: name, disabled: !!settings.font && settings.font !== 'sans' && !supportsWatermarkFont,
                  }))]}
                  onChange={(key) => {
                    const choice = watermarkTemplates.find((entry) => entry.key === key);
                    if (choice) edit({ watermark: choice.settings });
                  }} />
              )}
              <div className="row">
                <span className="row-label">{t('exportPage.text')}</span>
                <input
                  className="unit-field"
                  style={{ flex: 1, textAlign: 'left', padding: '0 6px' }}
                  value={r.watermark?.text ?? ''}
                  maxLength={200}
                  placeholder={t('exportPage.none2')}
                  onChange={(e) => edit({ watermark: { ...(r.watermark ?? { position: 'bottom-right' as const, opacity: 0.75, size: 0.045 }), text: e.target.value } })}
                />
              </div>
              <PillMenu<WatermarkFont>
                label={t('exportPage.font')}
                value={r.watermark?.font ?? 'sans'}
                options={[
                  { value: 'sans', label: t('exportPage.sans') },
                  { value: 'hand', label: t('exportPage.handwritten'), disabled: !supportsWatermarkFont },
                  { value: 'cjk', label: t('exportPage.chineseBrush'), disabled: !supportsWatermarkFont },
                ]}
                onChange={(font) => edit({ watermark: { ...(r.watermark ?? { text: '', position: 'bottom-right', opacity: 0.75, size: 0.045 }), font } })}
              />
              <PillMenu
                label={t('exportPage.position')}
                value={r.watermark?.position ?? 'bottom-right'}
                options={[
                  { value: 'bottom-right', label: t('exportPage.bottomRight') },
                  { value: 'bottom-left', label: t('exportPage.bottomLeft') },
                  { value: 'top-right', label: t('exportPage.topRight') },
                  { value: 'top-left', label: t('exportPage.topLeft') },
                  { value: 'center', label: t('exportPage.center') },
                ]}
                onChange={(v) => edit({ watermark: { ...(r.watermark ?? { text: '', opacity: 0.75, size: 0.045 }), position: v as never } })}
              />
              <ScrubSlider label={t('exportPage.opacity')} value={r.watermark?.opacity ?? 0.75} range={[0.05, 1]} zero={0.75} snap={0.05} format={(v) => `${Math.round(v * 100)}%`} onChange={(v) => edit({ watermark: { ...(r.watermark ?? { text: '', position: 'bottom-right' as const, size: 0.045 }), opacity: v } })} />
              <ScrubSlider label={t('exportPage.size')} value={r.watermark?.size ?? 0.045} range={[0.01, 0.2]} zero={0.045} snap={0.005} format={(v) => `${(v * 100).toFixed(1)}%`} onChange={(v) => edit({ watermark: { ...(r.watermark ?? { text: '', position: 'bottom-right' as const, opacity: 0.75 }), size: v } })} />
              <div className="caption">{t('exportPage.theWatermarkIsDrawnIntoTheExported')}</div>
            </Section>}
            <Section id="exp-summary" title={t('exportPage.summary')}>
              {!spaceSupported && <div className="caption">{t('exportPage.updateTheEngineToExportThisColour')}</div>}
              {bypassRefusal && <div className="caption">{bypassRefusal}</div>}
              <div className="caption">
                {r.format === 'di'
                  ? t('exportPage.cineonLog16BitUntaggedWideLatitude')
                  : sidecar.noFilm
                  ? t('exportPage.theDecodedPhotographIsExportedWithPost')
                  : writesEdits
                  ? t('exportPage.theFileIsTheCanvasSFrame')
                  : t('exportPage.thisEngineCannotExportTheCompleteFrame')}
              </div>
              {log.map((l, i) => l.outcome.kind !== 'unconfirmed' && (
                <div key={i} className="caption mono" style={{ color: l.outcome.kind === 'failed' ? 'var(--hist-r)' : undefined }}>
                  {l.name}: {outcomeText(l.outcome)}
                  {l.refreshPath && framePaths.has(l.refreshPath) && (
                    <button className="btn" data-testid="refresh-export-recipe" disabled={batch || !recipesReady || !supported}
                      onClick={() => void run([l.refreshPath!], l)}>
                      {t('dialogs.refresh')} · {t('exportPage.exportFormula')}
                    </button>
                  )}
                </div>
              ))}
              {log.some((l) => l.outcome.kind === 'written') && (
                <button
                  className="btn"
                  onClick={() => {
                    const w = log.find((l) => l.outcome.kind === 'written');
                    if (w && w.outcome.kind === 'written') void platform().reveal(w.outcome.path);
                  }}
                >
                  {t('exportPage.showInFolder')}
                </button>
              )}
            </Section>
          </div>
        </aside>
        <main className="export-proof" style={{ flexDirection: 'column' }}>
          {selection && (conflict ? <div role="alert">{t('exportPage.conflictDraft')}</div>
            : pendingEdits && <div role="status">{t('exportPage.unsavedDraft')}</div>)}
          {/* A 2D context keeps its initial gamut. Replace it when the new proof arrives. */}
          <canvas key={proofImage?.colorSpace ?? 'srgb'} ref={proof} data-testid="export-proof"
            style={{ display: proofImage ? undefined : 'none' }} />
          {proofMessage && <div className="caption" role="status">{proofMessage}</div>}
          {proofImage && <div className="caption" data-testid="proof-stats">
            {t('exportPage.exportProof')} · {proofImage.proof.file_width} × {proofImage.proof.file_height}
            {proofImage.proof.image && (proofImage.proof.image.width !== proofImage.proof.file_width || proofImage.proof.image.height !== proofImage.proof.file_height)
              ? <> → {t('exportPage.card2')} {proofImage.proof.image.width} × {proofImage.proof.image.height}</> : null}
            {' '}· {proofImage.proof.color_space} · {proofImage.proof.bit_depth} bit<br />
            {proofImage.proof.encoding === 'cineon'
              ? t('exportPage.cineonShownThroughTheSuppliedDiView')
              : <>{t('exportPage.outsideTargetGamut')} {(100 * proofImage.proof.stats.outside_fraction).toFixed(2)}% · {t('exportPage.gamutMappingApplied')} {(100 * proofImage.proof.stats.moved_fraction).toFixed(2)}% · {t('exportPage.clipped')} {(100 * proofImage.proof.stats.clipped_fraction).toFixed(2)}%</>}
            {proofResult?.format === 'jpeg' && <><br />{t('exportPage.beforeJpegCompressionCompressionArtifactsAreNot')}</>}
          </div>}
        </main>
        <aside className="export-strip">
          <div className="export-strip-head">
            <span>{t('exportPage.batch2')}</span>
            <button
              className="chip"
              data-testid="open-collage"
              disabled={frames.length < 2 || batch}
              title={frames.length < 2
                ? t('exportPage.pickAtLeastTwoFramesInThe')
                : t('exportPage.layThePickedFramesOutAsInstant')}
              onClick={() => setCollageFrames([...frames])}
            >
              {t('exportPage.instantCollage')}
            </button>
          </div>
          {frames.map((p) => (
            <div key={p} className={'export-cell' + (p === selection ? ' open' : '')}>
              {/* The whole photograph, turned, the crop under a mask — as the filmstrip (§7.7). */}
              <Thumb path={p} geometry={p === selection ? geometry : (saved[p] ?? GEOMETRY_DEFAULT)} height={120} />
              <span>{baseName(p)}</span>
            </div>
          ))}
        </aside>
      </div>
      {collageFrames && (
        <Suspense fallback={null}>
          <CollageDialog frames={collageFrames} onClose={() => setCollageFrames(null)} />
        </Suspense>
      )}
    </div>
  );
}
