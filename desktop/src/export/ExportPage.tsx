import { instantFrameFamily } from '@shared/instantFrame';
import { useFramePaperStyle } from '../state/borders';
// ExportPage.tsx — the export page (`Export/ExportPage.swift`, drawn to
// `reference_layout/Export_Page`): recipes on the left, the frame in the
// middle, the batch (the picked frames) on the right.
//
// The batch freezes settings before its first export and leaves the editor
// on the same photograph. The host opens private frames one at a time.

import { Suspense, lazy, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Checkbox, NumberField, PillMenu, ScrubSlider, Section } from '../controls/controls';
import { t, tz } from '../i18n';
import { platform, baseName } from '../platform';
import { sessionStore, setPages, useSession } from '../state/session';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { settingsStore, useSettings } from '../state/settings';
import { hostPort } from '../ports/host';
import type { ProofReply } from '../ports/exportHost';
import { hostMessage } from '../i18n/hostMessages';
import { Thumb } from '../windows/Filmstrip';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { isPairPath } from '@shared/pair';
import { paintOutput } from '../image/colorSpace';
import { type ExportRecipe, editRecipe, recipeSummary, DEFAULT_RECIPES, NAME_TOKENS, EXPORT_SPACES, type NameToken, decodeRecipes, extensionOf, type WatermarkFont } from './recipes';
import { captureExportFrames, exportCube, exportFrame, ExportTargets, renderProof, hostWrites, missingBorderMessage, outputFor, targetFor, type ExportJob, type ExportOutcome } from './exporter';
import { runBatch } from './batchRunner';
import { packPort, type PackPreset } from '../ports/packs';
import { packedExportRecipe, packedWatermark } from './packRecipes';
const CollageDialog = lazy(() => import('./CollageDialog').then((m) => ({ default: m.CollageDialog })));
import { instantCaptionSettings } from './captionSettings';
import { poolPort } from '../ports/pool';

const TOKEN_LABEL: Record<NameToken, () => string> = {
  originalName: () => tz('Org. Name', '原文件名'),
  filmStock: () => tz('Film', '胶片'),
  printStock: () => tz('Print', '相纸'),
  date: () => tz('Date', '日期'),
};

export interface ExportProgress {
  done: number;
  total: number;
  /** The active job's fraction and stage, from the host's progress events. */
  fraction: number;
  stage: string | null;
  /** Stopped by the person: the bar is at rest and no stage is under way. */
  stopped?: boolean;
}

const STAGE_LABEL: Record<string, () => string> = {
  render: () => tz('rendering', '渲染中'),
  transform: () => tz('encoding', '编码中'),
  encode: () => tz('encoding', '编码中'),
  done: () => tz('done', '完成'),
};

/** Whole-batch completion in percent: finished frames plus the active one. */
export function progressPercent(p: ExportProgress): number {
  const frames = Math.min(p.total, p.done + (p.stage === 'done' ? 1 : p.fraction));
  return Math.round((100 * frames) / Math.max(1, p.total));
}

export function progressText(p: ExportProgress): string {
  const base = tz(`${p.done} of ${p.total} processed`, `已处理 ${p.done} / ${p.total}`);
  if (p.stopped) return `${base} · ${tz('stopped', '已停止')}`;
  if (p.done >= p.total || !p.stage) return base;
  return `${base} · ${(STAGE_LABEL[p.stage] ?? (() => p.stage!))()} ${Math.round(p.fraction * 100)}%`;
}

async function loadRecipes(): Promise<ExportRecipe[]> {
  try {
    return decodeRecipes(await platform().storeRead('Export', 'recipes.json'));
  } catch {
    return DEFAULT_RECIPES;
  }
}

export function ExportPage({ editorVisible = true }: { editorVisible?: boolean }) {
  const [lastRecipe, setLastRecipe] = useState<ExportRecipe | null>(null);
  const [scope, setScope] = useState<'current' | 'selected'>('selected');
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
  const picked = useSession((s) => s.picked);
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
  const developing = useSession((s) => s.developing || s.redecoding);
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
  const [log, setLog] = useState<{ name: string; outcome: ExportOutcome }[]>([]);
  const [progress, setProgress] = useState<ExportProgress | null>(null);
  const [collageOpen, setCollageOpen] = useState(false);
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
    let live = true;
    setRecipesReady(false);
    void Promise.all([
      loadRecipes(), platform().storeRead('Export', 'last-used.json').catch(() => null),
    ]).then(([available, last]) => {
      if (!live) return;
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

  // A page opened anew starts clean: the previous batch's bar text and log
  // belong to that batch. (The page cannot be closed while one runs.)
  useEffect(() => {
    if (!open) { fromEditor.current = false; setScope('selected'); }
    if (open && !sessionStore.getState().batchExporting) { setProgress(null); setLog([]); }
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
  const missingBorder = pinnedBorder && !cardPaper && proofRecipe.instantFrame && proofRecipe.format !== 'di'
    && !sidecar.noFilm && instantFrameFamily(params.filmStock) ? missingBorderMessage(pinnedBorder) : '';
  const proofNoFilm = proofRecipe.format !== 'di' && sidecar.noFilm === true;
  const bypassRefusal = sidecar.noFilm && proofRecipe.format === 'di' ? tz('Enable film simulation before exporting a Digital Intermediate.', '请启用胶片模拟后再导出数字中间片。') : !proofNoFilm ? null
    : pair || (selection && isPairPath(selection)) || params.filmEdge.pair
      ? tz('Export without film simulation is unavailable for half-frame pairs. Enable film simulation.', '半格拼接不能关闭胶片模拟，请启用胶片模拟后导出。')
      : !gate.noFilm
        ? tz('This engine cannot export without film simulation. Update the engine or enable film simulation.', '此引擎不支持不应用胶片模拟的导出。请更新引擎或启用胶片模拟。')
        : null;
  // A pending recipe may keep the same photograph and film mode's last
  // proof. Neither a new photograph nor a bypass toggle inherits old pixels.
  const proofImage = proofResult?.path === selection && proofResult.noFilm === proofNoFilm ? proofResult.image : null;
  const importedRecipes = packRecipes.flatMap((entry) => {
    const recipe = packedExportRecipe(entry);
    return recipe ? [{ key: `${entry.pack.id}@${entry.pack.version}`, recipe }] : [];
  });
  const watermarkTemplates = packWatermarks.flatMap((entry) => {
    const settings = packedWatermark(entry);
    return settings ? [{ key: `${entry.pack.id}@${entry.pack.version}`, name: entry.pack.name || entry.pack.id, settings }] : [];
  });
  const save = (next: ExportRecipe[]) => {
    setRecipes(next);
    void platform().storeWrite('Export', 'recipes.json', next).catch(() => {});
  };
  const edit = (patch: Partial<ExportRecipe>) => {
    const next = editRecipe(recipes, current, patch);
    save(next.recipes);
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
    if (bypassRefusal || missingBorder) {
      setProofResult(null); setProofStatus(bypassRefusal ?? missingBorder); return;
    }
    if (!open || !selection || batch || developing || !engineSession) {
      setProofStatus(open && selection ? tz('Waiting for the image…', '正在等待照片…') : '');
      return;
    }
    if (!hello?.methods?.includes('render_proof') || (proofRecipe.format === 'di' && !hello.methods.includes('export_cineon'))) {
      setProofResult(null);
      setProofStatus(proofRecipe.format === 'di'
        ? tz('Digital Intermediate proofing is unavailable.', '数字中间片软打样尚不可用。')
        : tz('Update the engine to use export soft proofing.', '请更新引擎以使用导出软打样。'));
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
            { outputFormats: hello.output_formats, frameOptions: hello.frame_options,
              cancelled: () => obsolete, active: (value) => { job = value; } });
          if (!obsolete && generation === proofGeneration.current && result) {
            setProofResult({ path: selection, format: recipe.format, noFilm: proofNoFilm, image: result });
            setProofBusy(false); setProofStatus('');
          }
        } catch (e) {
          if (!obsolete) { setProofBusy(false); setProofStatus(e instanceof Error ? e.message : String(e)); }
        }
      })();
    }, 200);
    return () => {
      obsolete = true; clearTimeout(timer);
      if (job) void hostPort().cancel(job.session, job.progressId).catch(() => {});
    };
  }, [open, selection, batch, developing, engineSession, sidecar, native, metadata, pair, pairInfo, proofRecipe, proofNoFilm, bypassRefusal, missingBorder, cardPaper, hello, catalog, gate, display, proofEdge, instantCaptionOn, instantCaptionText, instantCaptionDate, instantCaptionFilm, instantCaptionShutter, instantCaptionAperture, instantCaptionIso, instantCaptionDateStyle, instantDevelopment, instantGloss, paper]);

  const frames = scope === 'selected' && picked.length ? picked : selection ? [selection] : [];
  const writesEdits = hostWrites(hello?.methods as string[] | undefined);
  const spaceSupported = ['sRGB', 'display-p3', 'prophoto'].includes(r.colorSpace) || !!hello?.export_spaces?.includes(r.colorSpace);
  const supported = !bypassRefusal && (r.format === 'di' ? gate.digitalIntermediate && !!hello?.methods?.includes('export_cineon') : writesEdits && spaceSupported);
  const size = native ? outputFor(r, geometry, native) : null;
  const proofMessage = proofBusy
    ? proofImage ? tz('Updating export proof…', '正在更新导出软打样…') : tz('Preparing export proof…', '正在生成导出软打样…')
    : proofStatus;

  const run = async (paths = [...frames]) => {
    if (!recipesReady || !paths.length || sessionStore.getState().batchExporting) return;
    // This snapshot includes unsaved edits to the selected photo. No later
    // state read supplies parameters to an already-started batch.
    const state = sessionStore.getState();
    const recipe = structuredClone(r);
    setNotice(null);
    const methods = state.hello?.methods ? [...state.hello.methods] : undefined;
    const selected = state.selection ? {
      path: state.selection, sidecar: structuredClone(state.sidecar),
      session: !state.developing && !state.redecoding ? state.engineSession ?? undefined : undefined,
      native: state.nativeSize ?? undefined, dateTaken: state.metadata?.datetime_original, metadata: state.metadata,
      pair: state.pair, pairInfo: state.pairInfo,
    } : null;
    stop.current = false;
    const controller = new AbortController();
    batchAbort.current = controller;
    setLog([]);
    setProgress({ done: 0, total: paths.length, fraction: 0, stage: null });
    sessionStore.setState({ batchExporting: true });
    let done = 0;
    const outcomes: ExportOutcome[] = [];
    // The host reports a private job's progress under its progress id
    // (HOST-PROTOCOL.md, Events). Only the active job moves the bar.
    const unsubscribe = hostPort().onEvent?.((e) => {
      const job = active.current;
      if (!job || e.event !== 'progress' || e.progress_id !== job.progressId) return;
      const fraction = Number(e.fraction);
      setProgress((p) => p && {
        ...p,
        fraction: Number.isFinite(fraction) ? Math.min(1, Math.max(0, fraction)) : p.fraction,
        stage: typeof e.stage === 'string' ? e.stage : p.stage,
      });
    });
    try {
      const prepared = await captureExportFrames(paths, selected, state.catalog, state.gate,
        settingsStore.getState().recalculateEffectsAfterCrop, () => stop.current, settingsStore.getState(),
        instantCaptionSettings(),
        { development: settingsStore.getState().instantDevelopment, gloss: settingsStore.getState().instantGloss, paper });
      laneCount.current = 0;
      laneJobs.current.clear();
      // One lane per background host; the runner takes the workspace lease,
      // starts the pool, and releases both before it returns.
      const budget = settingsStore.getState();
      const batchStarted = performance.now();
      const targets = new ExportTargets();
      const pool = poolPort();
      const { results } = await runBatch({
        items: prepared,
        wantedWorkers: budget.renderPoolWorkers || 1,
        signal: controller.signal,
        budget: {
          gpuBudgetGiB: budget.renderGpuBudgetGiB,
          hostBudgetGiB: budget.renderHostBudgetGiB,
          dimensions: (item) => 'error' in item ? 'skip' : item.frame.native ?? null,
          sample: () => methods?.includes('memory_report') ? hostPort().memoryReport(1500) : Promise.resolve({}),
        },
        pool: {
          maxWorkers: pool.maxWorkers,
          available: () => pool.available(),
          ensure: (count) => pool.ensure(count),
          shutdown: () => pool.shutdown(),
          transport: (lane) => pool.exportWorker(lane),
        },
        beginLease: () => platform().workspaceBegin(),
        endLease: (lease) => lease === null ? Promise.resolve() : platform().workspaceEnd(lease),
        onWorkers: (workers) => {
          laneCount.current = workers;
          platform().log('info', `render pool: ${workers} worker(s) for ${prepared.length} frame(s)`);
        },
        onAdmission: (decision) => platform().log('info', `render pool admission: ${JSON.stringify(decision)}`),
        onPoolError: (e) => platform().log('warn', `render pool unavailable, exporting on the interactive host: ${String(e)}`),
        onShutdownError: (e) => platform().log('error', `render pool shutdown: ${String(e)}`),
        onLeaseError: (e) => platform().log('error', `export lease: ${String(e)}`),
        runOne: async (item, lane, laneTransport) => {
          if (stop.current) return null;
          if ('error' in item) return { kind: 'failed', message: item.error } as ExportOutcome;
          return await exportFrame(recipe, item.frame, state.catalog, methods, {
            tiffOptions: state.hello?.tiff_options,
            frameOptions: state.hello?.frame_options,
            outputFormats: state.hello?.output_formats,
            cancelled: () => stop.current,
            active: (job) => {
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
        },
      });
      let writtenCount = 0;
      let skippedCount = 0;
      let failedCount = 0;
      let cancelledCount = 0;
      for (let index = 0; index < prepared.length; index++) {
        const item = prepared[index]!;
        const outcome = results[index] ?? null;
        if (!outcome) continue;
        if (outcome.kind === 'failed') {
          failedCount += 1;
          platform().log('error', `export ${baseName(item.path)}: ${JSON.stringify(outcome)}`);
        } else if (outcome.kind === 'written') {
          writtenCount += 1;
        } else if (outcome.kind === 'skipped') {
          skippedCount += 1;
        } else if (outcome.kind === 'cancelled') {
          cancelledCount += 1;
        }
        setLog((l) => [...l, { name: baseName(item.path), outcome }]);
        outcomes.push(outcome);
        if (outcome.kind === 'cancelled') break;
        setProgress({ done: ++done, total: paths.length, fraction: 0, stage: null });
      }
      platform().log(
        failedCount > 0 ? 'warn' : 'info',
        `export batch finished: total=${prepared.length} written=${writtenCount} skipped=${skippedCount} failed=${failedCount} cancelled=${cancelledCount} elapsed_ms=${Math.round(performance.now() - batchStarted)}`,
      );
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      platform().log('error', `export batch: ${message}`);
      setLog((l) => [...l, { name: tz('Batch', '批量导出'), outcome: { kind: 'failed', message } }]);
      outcomes.push({ kind: 'failed', message });
    } finally {
      unsubscribe?.();
      active.current = null;
      batchAbort.current = null;
      laneJobs.current.clear();
      laneCount.current = 0;
      sessionStore.setState({ batchExporting: false });
      // No stage outlives the batch, whether it finished, failed or was
      // stopped: the bar rests on the frames that were processed.
      setProgress((p) => p && { ...p, fraction: 0, stage: null, ...(stop.current ? { stopped: true } : {}) });
    }
    if (stop.current) return;
    const written = outcomes.filter((item) => item.kind === 'written');
    const failures = outcomes.filter((item) => item.kind === 'failed');
    const skipped = outcomes.filter((item) => item.kind === 'skipped').length;
    if (failures.length) {
      const summary = tz(`${written.length} written, ${skipped} skipped, ${failures.length} failed.`, `已写入 ${written.length} 张，跳过 ${skipped} 张，失败 ${failures.length} 张。`);
      await platform().message(tz('Export finished', '导出完成'), summary + '\n' + failures[0]!.message, 'warning');
    } else if (written.length || skipped) {
      if (written.length) {
        setLastRecipe(recipe);
        await platform().storeWrite('Export', 'last-used.json', recipe.id).catch(() => {});
      }
      setNotice({ message: tz(`${written.length} exported`, `已导出 ${written.length} 张`) +
        (skipped ? tz(` · ${skipped} skipped`, ` · 跳过 ${skipped} 张`) : ''), path: written[0]?.path });
      if (open && fromEditor.current) setPages({ exportOpen: false });
    }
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

  const currentLabel = tz('Export current photo', '导出当前照片');
  const selectedLabel = tz(`Export ${picked.length} selected`, `导出选中的 ${picked.length} 张`);
  const configure = (next: typeof scope) => {
    fromEditor.current = true;
    setScope(next);
    setPages({ exportOpen: true });
  };
  const quick = (next: typeof scope) => {
    if (!lastRecipe || !supported || lastRecipe.id !== r.id) { configure(next); return; }
    void run(next === 'selected' ? [...picked] : selection ? [selection] : []);
  };
  const result = notice && <div className="export-notice" role="status">
    {notice.message}
    {notice.path && <button className="btn" onClick={() => void platform().reveal(notice.path!)}>{tz('Open folder', '打开文件夹')}</button>}
    <button className="icon-btn" aria-label={tz('Dismiss', '关闭提示')} onClick={() => setNotice(null)}>×</button>
  </div>;
  if (!open) {
    if (!editorVisible || !selection) return null;
    const disabled = !recipesReady || (!!pair && (!pairInfo?.left?.available || !pairInfo?.right?.available));
    const destination = r.folder.kind === 'fixed' ? r.folder.path : tz('Beside original', '原图旁');
    const summary = [r.format.toUpperCase(), r.colorSpace, [destination, r.subfolder].filter(Boolean).join('/')].join(' · ');
    return <><div className="quick-export">
      {batch ? <><span role="status">{progress ? progressText(progress) : tz('Exporting…', '正在导出…')}</span><button className="btn" onClick={cancel}>{tz('Stop', '停止')}</button></> : <>
        {lastRecipe && <span className="quick-summary" title={summary}>{summary}</span>}
        <button className="btn" disabled={disabled} onClick={() => quick('current')} data-testid="quick-current">{currentLabel}</button>
        <DropdownMenu.Root><DropdownMenu.Trigger asChild>
          <button className="btn" disabled={disabled} aria-label={tz('Export options', '导出选项')}>▾</button>
        </DropdownMenu.Trigger><DropdownMenu.Portal><DropdownMenu.Content className="menu" align="end">
          {picked.length > 1 && <DropdownMenu.Item className="menu-item" onSelect={() => quick('selected')}>{selectedLabel}</DropdownMenu.Item>}
          <DropdownMenu.Item className="menu-item" onSelect={() => configure('selected')}>{tz('Export settings…', '导出设置…')}</DropdownMenu.Item>
        </DropdownMenu.Content></DropdownMenu.Portal></DropdownMenu.Root>
      </>}
    </div>{result}</>;
  }
  return (
    <div className="export-page" data-testid="export-page">
      {result}
      <div className="topbar">
        <span style={{ fontWeight: 700, fontSize: 'var(--fs-rail-title)' }}>{t('helpExport')}</span>
        <span className="bar-status" data-testid="export-status">
          {progress ? progressText(progress) : ''}
        </span>
        <span className="pill-menu" style={{ marginRight: 12 }}>
          {picked.length > 1 ? <select aria-label={tz('Export scope', '导出范围')} value={scope} disabled={batch} onChange={(e) => setScope(e.target.value as typeof scope)}>
            <option value="current">{currentLabel}</option><option value="selected">{selectedLabel}</option>
          </select> : tz('1 photo', '1 张照片')}
        </span>
        {batch ? (
          <button className="btn" onClick={cancel}>
            {tz('Stop', '停止')}
          </button>
        ) : (
          <>
            <button className="btn" onClick={() => setPages({ exportOpen: false })} style={{ marginRight: 8 }}>
              {tz('Close', '关闭')}
            </button>
            <button className="btn primary" disabled={!recipesReady || !frames.length || !supported} onClick={() => void run()} data-testid="export-run">
              {frames.length > 1 ? selectedLabel : currentLabel}
            </button>
          </>
        )}
      </div>
      {progress && (
        <div className="export-progress" role="progressbar" aria-label={tz('Export progress', '导出进度')}
          aria-valuemin={0} aria-valuemax={100} aria-valuenow={progressPercent(progress)} data-testid="export-progress">
          <div className="export-progress-fill" style={{ width: `${progressPercent(progress)}%` }} />
        </div>
      )}
      <div className="export-body">
        <aside className="rail left" style={{ pointerEvents: batch ? 'none' : undefined }}>
          <div className="rail-scroll">
            <Section
              id="exp-recipes"
              title={tz('Export Formula', '导出配方')}
              menu={[
                { label: tz('Restore the built-in recipes', '恢复内置配方'), onSelect: () => { save(DEFAULT_RECIPES); setCurrent(0); } },
                {
                label: tz('Export the print as a .cube LUT + manifest + OCIO…', '将相纸导出为 .cube LUT + manifest + OCIO…'),
                  onSelect: () => void exportCube(params.printStock, `${params.printStock}.cube`).catch((e) => platform().message('ClearRoll', String(e), 'error')),
                },
              ]}
            >
              {importedRecipes.length > 0 && (
                <PillMenu label={tz('Pack presets', '包预设')} value=""
                  options={[{ value: '', label: tz('Copy a preset…', '复制预设…') }, ...importedRecipes.map(({ key, recipe }) => ({ value: key, label: recipe.name }))]}
                  onChange={(key) => {
                    const choice = importedRecipes.find((entry) => entry.key === key);
                    if (!choice) return;
                    save([...recipes, { ...choice.recipe, id: `custom-${crypto.randomUUID()}` }]);
                    setCurrent(recipes.length);
                  }} />
              )}
              <div className="recipe-list">
                {recipes.map((x, i) => (
                  <div key={x.id} className={'stock-row' + (i === current ? ' selected' : '')} onClick={() => setCurrent(i)}>
                    <span className="name" title={recipeSummary(x)}>{x.name}</span>
                  </div>
                ))}
              </div>
              <div className="row" style={{ justifyContent: 'flex-end', gap: 6 }}>
                <button className="icon-btn" title={tz('Add a recipe', '新建配方')} onClick={() => save([...recipes, { ...r, id: 'r' + Date.now(), name: r.name + ' ' + tz('copy', '副本') }])}>
                  +
                </button>
                <button className="icon-btn" title={tz('Remove this recipe', '删除此配方')} disabled={recipes.length <= 1} onClick={() => { save(recipes.filter((_, i) => i !== current)); setCurrent(0); }}>
                  −
                </button>
              </div>
              <div className="row">
                <span className="row-label">{tz('Name', '名称')}</span>
                <input className="unit-field" style={{ flex: 1, textAlign: 'left', padding: '0 6px' }} value={r.name} onChange={(e) => edit({ name: e.target.value })} />
              </div>
            </Section>
            <Section id="exp-location" title={tz('Location', '位置')}>
              <div className="row">
                <span className="row-label">{tz('Folder', '文件夹')}</span>
                <button
                  className="pill-menu fill"
                  title={r.folder.kind === 'fixed' ? r.folder.path : undefined}
                  onClick={async () => {
                    const p = await platform().pickFolder(tz('Export to…', '导出到…'));
                    if (p) edit({ folder: { kind: 'fixed', path: p } });
                  }}
                >
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{r.folder.kind === 'fixed' ? r.folder.path : tz('Beside the original', '原图旁')}</span>
                </button>
                {r.folder.kind === 'fixed' && (
                  <button className="icon-btn" title={tz('Beside the original', '原图旁')} onClick={() => edit({ folder: { kind: 'besideOriginal' } })}>
                    ×
                  </button>
                )}
              </div>
              <div className="row">
                <span className="row-label">{tz('Subfolder', '子文件夹')}</span>
                <input className="unit-field" style={{ flex: 1, textAlign: 'left', padding: '0 6px' }} value={r.subfolder} onChange={(e) => edit({ subfolder: e.target.value.replace(/[\\/:]/g, '-') })} />
              </div>
              <PillMenu
                label={tz('Existing File', '已有文件')}
                value={r.existing}
                fill
                options={[
                  { value: 'addSuffix', label: tz('Add a number', '添加后缀') },
                  { value: 'overwrite', label: tz('Overwrite', '覆盖') },
                  { value: 'skip', label: tz('Keep (skip)', '跳过') },
                ]}
                onChange={(v) => edit({ existing: v })}
              />
            </Section>
            <Section id="exp-naming" title={tz('Naming', '命名')}>
              <div className="row" style={{ flexWrap: 'wrap', gap: 4 }}>
                <span className="row-label">{tz('Format', '格式')}</span>
                {r.naming.order.map((tok, i) => (
                  <button
                    key={tok}
                    className={'chip' + (r.naming.tokens.includes(tok) ? ' on' : '')}
                    title={tz('Click to include; Alt-click to move left', '点击加入；按住 Alt 点击左移')}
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
                <span className="row-label">{tz('Sample', '示例')}</span>
                <span className="caption" style={{ userSelect: 'text' }} data-testid="export-sample">
                  {sample}
                </span>
              </div>
            </Section>
            <Section id="exp-format" title={tz('Format and Size', '格式与尺寸')}>
              <div className="caption" data-testid="recipe-summary">{recipeSummary(r)}</div>
              <div className="row">
                <span className="row-label">{tz('Format', '格式')}</span>
                <PillMenu
                  value={r.format}
                  options={[
                    { value: 'jpeg', label: 'JPEG' },
                    { value: 'png', label: 'PNG' },
                    { value: 'tiff', label: 'TIFF' },
                    { value: 'di', label: tz('Cineon DI / HDR', 'Cineon DI / HDR'), disabled: !sessionStore.getState().gate.digitalIntermediate },
                  ]}
                  onChange={(v) => edit({ format: v, bitDepth: v === 'jpeg' || (v === 'png' && !supportsPng16) ? 8 : r.bitDepth })}
                />
                <PillMenu
                  value={r.bitDepth}
                  disabled={r.format === 'jpeg' || r.format === 'di' || (r.format === 'png' && !supportsPng16)}
                  reason={r.format === 'png' ? tz('This engine supports 8-bit PNG.', '此引擎支持 8 位 PNG。') : undefined}
                  options={[
                    { value: 8, label: tz('8 bit', '8 位') },
                    { value: 16, label: tz('16 bit', '16 位') },
                  ]}
                  onChange={(v) => edit({ bitDepth: v })}
                />
              </div>
              <PillMenu
                label={tz('Color Space', '色彩空间')}
                value={r.colorSpace}
                fill
                disabled={r.format === 'di'}
                options={EXPORT_SPACES}
                onChange={(v) => edit({ colorSpace: v })}
              />
              <ScrubSlider label={tz('Quality', '质量')} value={r.quality} range={[10, 100]} zero={92} snap={5} format={(v) => v.toFixed(0)} disabled={r.format !== 'jpeg'} onChange={(v) => edit({ quality: Math.round(v) })} />
              {(r.format === 'tiff' || r.format === 'di') && <>
                <PillMenu label={tz('Compression', '压缩')} value={r.tiffCompression ?? 'none'}
                  options={[{ value: 'none', label: tz('None', '无压缩') }, { value: 'lzw', label: tz('LZW (lossless)', 'LZW（无损）'), disabled: !hello?.tiff_options?.includes('lzw') },
                    { value: 'deflate', label: tz('Deflate (lossless, smaller)', 'Deflate（无损，更小）'), disabled: !hello?.tiff_options?.includes('deflate') }]}
                  onChange={(v) => edit({ tiffCompression: v })} />
                <Checkbox label={tz('Embed preview page', '嵌入预览页')} on={r.format === 'di' || !!r.embedsPreview}
                  disabled={r.format === 'di' || !hello?.tiff_options?.includes('preview-page')}
                  onChange={(v) => edit({ embedsPreview: v })} />
              </>}
              <div className="row">
                <span className="row-label">{tz('Long Edge', '长边')}</span>
                <Checkbox on={r.longEdge === 0} label={tz('Original size', '原始尺寸')} onChange={(v) => edit({ longEdge: v ? 0 : 3000 })} />
                <span className="caption">{tz('Original', '原始')}</span>
                {r.longEdge > 0 && <NumberField value={r.longEdge} decimals={0} onCommit={(v) => edit({ longEdge: Math.max(16, Math.round(v)) })} />}
                <span className="caption num">{size ? `${size.width} × ${size.height}` : ''}</span>
              </div>
              <div className="row">
                <span className="row-label">{tz('Card', '相纸边框')}</span>
                <Checkbox
                  label={tz('Instant print frame', '拍立得相框')}
                  on={r.format !== 'di' && !!r.instantFrame}
                  disabled={r.format === 'di' || !hello?.frame_options?.includes('instant-card')}
                  onChange={(v) => edit({ instantFrame: v })}
                />
              </div>
              <div className="caption">
                {!hello?.frame_options?.includes('instant-card')
                  ? tz('Update the engine to write instant-print cards.', '请更新引擎以写入拍立得相框。')
                  : !hello?.frame_options?.includes('instant-paper')
                  ? tz('Update the engine to write a chosen paper border; this host writes the stock paper.', '请更新引擎以写入所选相纸边框；当前引擎只会写原厂相纸。')
                  : tz(
                    'A Polaroid or Instax film gets its card at the film’s own proportions, wearing the border chosen in the Polaroid tab; other films and the Digital Intermediate ignore it.',
                    '拍立得/Instax 胶片会按该相纸的真实比例加上相纸卡片，并使用「拍立得」标签页里选好的边框；其它胶片与数字中间片不使用。',
                )}
              </div>
              {hello?.frame_options?.includes('instant-card') && r.format !== 'di' && r.instantFrame && (
                <div className="caption">
                  {tz(
                    'The proof shows the physical card’s rounded cut-out. PNG keeps the transparent corners. JPEG and TIFF export square corners.',
                    '软打样会显示相纸的圆角切口。PNG 保留透明圆角，JPEG 和 TIFF 导出直角。',
                  )}
                </div>
              )}
            </Section>
            <Section id="exp-watermark" title={tz('Watermark', '水印')}>
              {watermarkTemplates.length > 0 && (
                <PillMenu label={tz('Template', '模板')} value=""
                  options={[{ value: '', label: tz('Apply a template…', '应用模板…') }, ...watermarkTemplates.map(({ key, name, settings }) => ({
                    value: key, label: name, disabled: !!settings.font && settings.font !== 'sans' && !supportsWatermarkFont,
                  }))]}
                  onChange={(key) => {
                    const choice = watermarkTemplates.find((entry) => entry.key === key);
                    if (choice) edit({ watermark: choice.settings });
                  }} />
              )}
              <div className="row">
                <span className="row-label">{tz('Text', '文字')}</span>
                <input
                  className="unit-field"
                  style={{ flex: 1, textAlign: 'left', padding: '0 6px' }}
                  value={r.watermark?.text ?? ''}
                  maxLength={200}
                  placeholder={tz('None', '无')}
                  onChange={(e) => edit({ watermark: { ...(r.watermark ?? { position: 'bottom-right' as const, opacity: 0.75, size: 0.045 }), text: e.target.value } })}
                />
              </div>
              <PillMenu<WatermarkFont>
                label={tz('Font', '字体')}
                value={r.watermark?.font ?? 'sans'}
                options={[
                  { value: 'sans', label: tz('Sans', '无衬线') },
                  { value: 'hand', label: tz('Handwritten', '手写体'), disabled: !supportsWatermarkFont },
                  { value: 'cjk', label: tz('Chinese brush', '中文毛笔体'), disabled: !supportsWatermarkFont },
                ]}
                onChange={(font) => edit({ watermark: { ...(r.watermark ?? { text: '', position: 'bottom-right', opacity: 0.75, size: 0.045 }), font } })}
              />
              <PillMenu
                label={tz('Position', '位置')}
                value={r.watermark?.position ?? 'bottom-right'}
                options={[
                  { value: 'bottom-right', label: tz('Bottom right', '右下') },
                  { value: 'bottom-left', label: tz('Bottom left', '左下') },
                  { value: 'top-right', label: tz('Top right', '右上') },
                  { value: 'top-left', label: tz('Top left', '左上') },
                  { value: 'center', label: tz('Center', '居中') },
                ]}
                onChange={(v) => edit({ watermark: { ...(r.watermark ?? { text: '', opacity: 0.75, size: 0.045 }), position: v as never } })}
              />
              <ScrubSlider label={tz('Opacity', '不透明度')} value={r.watermark?.opacity ?? 0.75} range={[0.05, 1]} zero={0.75} snap={0.05} format={(v) => `${Math.round(v * 100)}%`} onChange={(v) => edit({ watermark: { ...(r.watermark ?? { text: '', position: 'bottom-right' as const, size: 0.045 }), opacity: v } })} />
              <ScrubSlider label={tz('Size', '字号')} value={r.watermark?.size ?? 0.045} range={[0.01, 0.2]} zero={0.045} snap={0.005} format={(v) => `${(v * 100).toFixed(1)}%`} onChange={(v) => edit({ watermark: { ...(r.watermark ?? { text: '', position: 'bottom-right' as const, opacity: 0.75 }), size: v } })} />
              <div className="caption">{tz('The watermark is drawn into the exported file; it is not shown on the canvas.', '水印写入导出文件，画布上不显示。')}</div>
            </Section>
            <Section id="exp-summary" title={tz('Summary', '摘要')}>
              {!spaceSupported && <div className="caption">{tz('Update the engine to export this colour space.', '请更新引擎以导出此色彩空间。')}</div>}
              {bypassRefusal && <div className="caption">{bypassRefusal}</div>}
              <div className="caption">
                {r.format === 'di'
                  ? tz('Cineon log, 16-bit, untagged, wide latitude: this is the negative, not the print, so 50D keeps about +9.5 EV beyond print white. Includes crop and rotation; Post-Dev is excluded. A view preview and both view LUTs accompany the file.', 'Cineon 对数、16 位、不嵌入 ICC，宽宽容度：这是负片而不是印片，50D 在印片白点之外仍保留约 +9.5 EV。保留裁剪和旋转，不包含显影后调整；文件附带视图预览和两个显示 LUT。')
                  : sidecar.noFilm
                  ? tz('The decoded photograph is exported with Post-Dev, crop and output colour conversion. Film simulation, Film Edge and Date Back do not apply.', '导出解码后的照片，保留显影后调整、裁剪和输出色彩转换，不应用胶片模拟、片边和日期后背。')
                  : writesEdits
                  ? tz('The file is the canvas’s frame: crop, rotation and Post-Dev included.', '文件即画布上的画面：包含裁剪、旋转与显影后调整。')
                  : tz('This engine cannot export the complete frame. Update the engine to export.', '此引擎不支持完整画面导出，请更新引擎后再导出。')}
              </div>
              {log.map((l, i) => (
                <div key={i} className="caption mono" style={{ color: l.outcome.kind === 'failed' ? 'var(--hist-r)' : undefined }}>
                  {l.name}: {l.outcome.kind === 'written' ? `→ ${l.outcome.path}` : l.outcome.kind === 'skipped' ? tz(`skipped (${l.outcome.path} exists)`, `已跳过（${l.outcome.path} 已存在）`) : l.outcome.kind === 'cancelled' ? tz('cancelled', '已取消') : hostMessage(l.outcome.message)}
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
                  {tz('Show in folder', '在文件夹中显示')}
                </button>
              )}
            </Section>
          </div>
        </aside>
        <main className="export-proof" style={{ flexDirection: 'column' }}>
          <canvas ref={proof} data-testid="export-proof" style={{ display: proofImage ? undefined : 'none' }} />
          {proofMessage && <div className="caption" role="status">{proofMessage}</div>}
          {proofImage && <div className="caption" data-testid="proof-stats">
            {tz('Export proof', '导出软打样')} · {proofImage.proof.file_width} × {proofImage.proof.file_height}
            {proofImage.proof.image && (proofImage.proof.image.width !== proofImage.proof.file_width || proofImage.proof.image.height !== proofImage.proof.file_height)
              ? <> → {tz('card', '相框')} {proofImage.proof.image.width} × {proofImage.proof.image.height}</> : null}
            {' '}· {proofImage.proof.color_space} · {proofImage.proof.bit_depth} bit<br />
            {proofImage.proof.encoding === 'cineon'
              ? tz('Cineon shown through the supplied DI view LUT; the file retains its untagged log codes.', '使用配套 DI 视图 LUT 显示；文件保留未标记色彩空间的对数码值。')
              : <>{tz('Outside target gamut', '超出目标色域')} {(100 * proofImage.proof.stats.outside_fraction).toFixed(2)}% · {tz('Gamut mapping applied', '色域映射作用')} {(100 * proofImage.proof.stats.moved_fraction).toFixed(2)}% · {tz('Clipped', '夹限')} {(100 * proofImage.proof.stats.clipped_fraction).toFixed(2)}%</>}
            {proofResult?.format === 'jpeg' && <><br />{tz('Before JPEG compression; compression artifacts are not simulated.', '显示 JPEG 压缩前的结果，不模拟压缩伪影。')}</>}
          </div>}
        </main>
        <aside className="export-strip">
          <div className="export-strip-head">
            <span>{tz('Batch', '批次')}</span>
            <button
              className="chip"
              data-testid="open-collage"
              disabled={frames.length < 2 || batch}
              title={frames.length < 2
                ? tz('Pick at least two frames in the Library first.', '请先在 Library 中挑选至少两张照片。')
                : tz('Lay the picked frames out as instant prints.', '把已选照片排成拍立得拼贴。')}
              onClick={() => setCollageOpen(true)}
            >
              {tz('Instant collage…', '拍立得拼图…')}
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
      {collageOpen && (
        <Suspense fallback={null}>
          <CollageDialog frames={frames} onClose={() => setCollageOpen(false)} />
        </Suspense>
      )}
    </div>
  );
}
