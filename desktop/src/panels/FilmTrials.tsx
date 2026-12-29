import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { OpenResult, ViewportROI } from '@shared/protocol';
import { decodeWire, isRawPath } from '@shared/whiteBalance';
import { pairSnapshotFor } from '@shared/pair';
import { stockRecipe } from '@shared/filmLook';
import { clamp, fullDelta, jsonEqual } from '@shared/params';
import { legacyProcessVersions, renderProcessVersion, type Sidecar } from '@shared/sidecar';
import { captureExportFrames, renderProof, type ExportJob, type FrameToExport } from '../export/exporter';
import { clearPreparedSession, prepareSessionForRecipe, type RecipePrepHost } from '../export/recipePrep';
import { instantCaptionSettings } from '../export/captionSettings';
import { DEFAULT_RECIPES } from '../export/recipes';
import { hostPort } from '../ports/host';
import { t } from '../i18n';
import { canEditPhotoVariants, selectFilmStock, sessionStore, setParams, undoBoundary, useSession, type SessionState } from '../state/session';
import { settingsStore } from '../state/settings';
import { TrialComparison, TrialImage, type TrialDetail } from './TrialComparison';
import { renderTrialPair, trialPair, type TrialSample as Sample } from './trialDetail';

type TrialMode = 'film' | 'paper' | 'strip';

function canComparePaper(sidecar: Sidecar, catalog: SessionState['catalog']): boolean {
  const { filmStock, scanFilm, digitalIntermediate } = sidecar.params;
  return !sidecar.noFilm && !scanFilm && !digitalIntermediate && !catalog.isPositive(filmStock)
    && catalog.papers.some((paper) => catalog.canPrint(filmStock, paper.id));
}

function trialId(mode: TrialMode, { params }: Sidecar) {
  if (mode === 'strip') return String(params.printBrightnessStops);
  return mode === 'paper' ? params.printStock : params.filmStock;
}

function trialRecipe(source: SessionState, base: Sidecar, mode: TrialMode, id: string): Sidecar {
  if (mode === 'strip') return { ...base, params: { ...base.params, printBrightnessStops: Number(id) } };
  const { catalog, sidecar } = source;
  const next = mode === 'film' ? stockRecipe(base, id, catalog, true)
    : { ...base, params: { ...base.params, printStock: id } };
  // Match the editor's stock pick. Returning to an opening material must
  // recover its exact pack pin, even after trying another stock.
  const packs = { ...next.packs };
  for (const kind of ['film', 'print'] as const) {
    const field = kind === 'film' ? 'filmStock' : 'printStock';
    const stock = next.params[field];
    const original = stock === sidecar.params[field] ? sidecar.packs?.[kind] : undefined;
    const ref = original ?? catalog.stock(stock)?.pack;
    if (ref) packs[kind] = ref;
    else delete packs[kind];
  }
  return { ...next, packs: Object.keys(packs).length ? packs : undefined };
}

function startPage(source: SessionState, mode: TrialMode) {
  const base = source.sidecar;
  const candidate = mode === 'film' ? trialRecipe(source, base, mode, trialId(mode, base)) : base;
  return { mode, base, pinned: candidate, candidate };
}

function paperChangeNotice({ mode, base, candidate }: ReturnType<typeof startPage>, catalog: SessionState['catalog']) {
  // The film page starts with the latest paper choice. A can be pinned
  // independently, and the opening document may still have a different paper.
  const { filmStock, printStock } = candidate.params;
  if (mode !== 'film' || base.curatedLookId || base.params.filmStock === filmStock ||
      base.params.printStock === printStock || catalog.canPrint(filmStock, base.params.printStock) ||
      !canComparePaper(base, catalog) || !canComparePaper(candidate, catalog)) return null;
  const original = catalog.stock(base.params.printStock), replacement = catalog.stock(printStock);
  if (original?.stage !== 'printing' || replacement?.stage !== 'printing' || !catalog.canPrint(filmStock, printStock)) return null;
  return t('filmTrials.paperChanged', { original: original.name, replacement: replacement.name });
}

function sameTrialSource(opened: Sidecar, live: Sidecar) {
  if (opened === live) return true;
  // A pending autosave can acknowledge the same draft while the sheet is
  // open. Never copy its old revision back into the editor on Apply.
  if (opened.params !== live.params || opened.raw === live.raw) return false;
  const withoutReceipt = (sc: Sidecar) => ({ ...sc, raw: { ...sc.raw, _spkRevision: undefined } });
  return jsonEqual(withoutReceipt(opened), withoutReceipt(live));
}

function sameTrialHost(source: SessionState, live: SessionState) {
  // Updating AI settings replaces the editor's hello. A new host handshake
  // replaces the ready state's hello even when it reuses both session IDs.
  if (source.hostState.phase === 'ready') {
    return live.hostState.phase === 'ready' && live.hostState.hello === source.hostState.hello;
  }
  return source.hostState === live.hostState && source.hello === live.hello;
}

function canInspect(source: SessionState, live: SessionState) {
  return sameTrialHost(source, live) && live.engineSession === source.engineSession && live.selection === source.selection &&
    live.pair === source.pair && live.displaySpace === source.displaySpace && live.catalog === source.catalog &&
    !live.externalEditConflict && !live.retouchBusy && !live.subjectDetecting && !live.batchExporting && !live.exportOpen &&
    !live.developing && !live.redecoding && !live.nativeSizePending && sameTrialSource(source.sidecar, live.sidecar);
}

const PAGE_SIZE = 4;
const SAMPLE_EDGE = 800;

function exposureLabel(stops: number) {
  return `${stops > 0 ? '+' : ''}${Number(stops.toFixed(2))} EV`;
}

function TrialSheet({ close }: { close: () => void }) {
  const [source] = useState(() => sessionStore.getState());
  const sameHost = useSession(s => sameTrialHost(source, s));
  const [page, setPage] = useState(() => startPage(source, 'film'));
  const { mode, candidate } = page;
  // Bypass, curated looks, pairs and non-printing modes need their own
  // editor transitions. Keep those on the existing single-mode pick path.
  const continuous = !source.pair && !source.sidecar.curatedLookId && canComparePaper(source.sidecar, source.catalog);
  const paperAvailable = canComparePaper(continuous ? candidate : source.sidecar, source.catalog);
  function changeMode(next: TrialMode) {
    if (mode === next || !sameTrialHost(source, sessionStore.getState())) return;
    setPage(continuous ? { ...page, mode: next, base: candidate } : startPage(source, next));
  }
  return <Dialog.Portal>
    <Dialog.Overlay className="dialog-overlay trial-overlay" />
    <Dialog.Content className="dialog trial-sheet" data-testid="film-trials-dialog" aria-describedby={undefined} onKeyDown={(e) => e.stopPropagation()}>
      <Dialog.Title>{t('filmTrials.filmContactSheet')}</Dialog.Title>
      <div className="trial-tools" role="group" aria-label={t('filmTrials.compareMaterial')}>
        <button type="button" className="btn" aria-pressed={mode === 'film'} disabled={!sameHost} onClick={() => changeMode('film')}>
          {t('filmTrials.compareFilms')}
        </button>
        <button type="button" className="btn" aria-pressed={mode === 'paper'} disabled={!sameHost || !paperAvailable}
          title={paperAvailable ? undefined : t('filmTrials.chooseANegativeFilmAndPaperTo')}
          onClick={() => changeMode('paper')}>
          {t('filmTrials.comparePapersLockFilm')}
        </button>
        <button type="button" className="btn" aria-pressed={mode === 'strip'} disabled={!sameHost || !paperAvailable || !!source.pair}
          title={t('filmTrials.compareEnlargerExposureOnOneNegativeWith')}
          onClick={() => changeMode('strip')}>
          {t('filmTrials.testStripLockMaterials')}
        </button>
      </div>
      <TrialSamples key={mode} trial={page} continuous={continuous} source={source} close={close}
        choose={recipe => setPage({ ...page, candidate: recipe })}
        pin={() => setPage({ ...page, pinned: candidate })} />
    </Dialog.Content>
  </Dialog.Portal>;
}

function TrialSamples({ trial, continuous, source, close, choose, pin }: {
  trial: ReturnType<typeof startPage>; continuous: boolean; source: SessionState; close: () => void;
  choose: (recipe: Sidecar) => void; pin: () => void;
}) {
  const { mode, base, pinned, candidate } = trial;
  const { sidecar, selection, catalog, gate, nativeSize, metadata, pair, pairInfo, hello } = source;
  const [opened, setOpened] = useState<OpenResult | null>(null);
  // The shared port outlives the process. Scope brush sync to this opening
  // and supply material roots on individual frames, never on the editor.
  const [preparation] = useState<RecipePrepHost>(() => {
    const host = hostPort();
    return { retouchSync: host.retouchSync?.bind(host) };
  });
  const trialSession = opened?.session;
  const jobs = useRef(Promise.resolve());
  const generation = useRef(0);
  const [openError, setOpenError] = useState('');
  const [applyError, setApplyError] = useState('');
  useEffect(() => {
    if (!selection) return;
    // Rendering a candidate installs its stock on the supplied session.
    // Candidates must never share this handle with the editor.
    const params = { ...fullDelta(sidecar.params, gate, catalog), preview_long_edge: SAMPLE_EDGE };
    const opening = Promise.resolve().then(() => {
      if (!sameTrialHost(source, sessionStore.getState())) throw Error(t('filmTrials.cancelled'));
      const version = renderProcessVersion(sidecar, hello?.process_versions ?? legacyProcessVersions);
      return pair ? hostPort().openPair(selection, params, pairSnapshotFor(pair, sidecar.params), version)
        : hostPort().open(selection, params, decodeWire(sidecar.decode, isRawPath(selection)), version);
    });
    let closed = false;
    void opening.then(result => { if (!closed) setOpened(result); },
      (error: unknown) => { if (!closed) setOpenError(String(error)); });
    return () => {
      closed = true;
      void opening.then(async ({ session }) => {
        await jobs.current;
        clearPreparedSession(preparation, session);
        // A restarted host can reuse an old trial session's id.
        if (!sameTrialHost(source, sessionStore.getState())) return;
        return hostPort().close(session);
      }).catch(() => {});
    };
  }, [selection, sidecar, gate, catalog, pair, hello, source, preparation]);
  const initial = trialId(mode, base);
  const [first] = useState(candidate);
  const [query, search] = useState('');
  const [page, turn] = useState(0);
  const [detail, setDetail] = useState<TrialDetail | null>(null);
  // A and B can have the same paper or EV but different underlying films.
  // Key images by the immutable recipe within this page, never by the axis alone.
  const [samples, setSamples] = useState(new Map<Sidecar, Sample>());
  const cache = useRef(new Map<Sidecar, Sample>());
  const choices = useMemo(() => {
    if (mode === 'strip') {
      const center = Number(initial);
      // Shift the five half-stop exposures at the ends of the enlarger's range.
      const firstAllowed = Math.ceil((-3 - center) * 2);
      const lastAllowed = Math.floor((3 - center) * 2);
      const first = clamp(-2, firstAllowed, lastAllowed - 4);
      return Array.from({ length: 5 }, (_, index) => {
        const stops = center + (first + index) / 2;
        return { id: String(stops), name: exposureLabel(stops) };
      });
    }
    const choices = mode === 'paper'
      ? catalog.papers.filter((paper) => catalog.canPrint(base.params.filmStock, paper.id))
      : catalog.films;
    return choices.sort((a, b) => Number(b.id === initial) - Number(a.id === initial));
  }, [catalog, initial, mode, base]);
  const recipes = useMemo(() => new Map(choices.map(({ id }) =>
    [id, id === initial ? first : trialRecipe(source, base, mode, id)])), [choices, initial, first, source, base, mode]);
  const options = useMemo(() => {
    const q = query.trim().toLowerCase();
    return choices.filter((stock) => stock.name.toLowerCase().includes(q) || stock.id.includes(q));
  }, [choices, query]);
  const visible = useMemo(() => (mode === 'strip' ? options : options.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE))
    .map(stock => ({ ...stock, recipe: recipes.get(stock.id)! })), [options, page, mode, recipes]);
  const a = samples.get(pinned), b = samples.get(candidate);
  // A prefetched tile and a delivered frame say nothing about the two
  // canvases the photographer is actually comparing, even for A === B.
  const [paintedA, markA] = useState<Sample>();
  const [paintedB, markB] = useState<Sample>();
  const sameHost = useSession(s => sameTrialHost(source, s));
  const current = useSession(s => canInspect(source, s));
  const comparison = useMemo(() => current ? trialPair(hello, opened, a, b) : null, [current, hello, opened, a, b]);
  const shown = detail?.pair === comparison ? detail : null;
  const pending = shown?.result === 'pending' ? shown : null;
  useLayoutEffect(() => { setDetail(null); }, [comparison, visible]);

  useEffect(() => {
    if (!selection || !hello || !trialSession) return;
    let obsolete = false;
    let job: ExportJob | null = null;
    const recalculate = settingsStore.getState().recalculateEffectsAfterCrop;
    const display = source.displaySpace ?? 'srgb';
    const active = () => {
      const live = sessionStore.getState();
      return !obsolete && (pending ? canInspect(source, live) : sameTrialHost(source, live) && !live.batchExporting);
    };
    const render = async (frame: FrameToExport, region?: ViewportROI) => {
      const progressId = 'film-trial-' + crypto.randomUUID();
      job = { session: trialSession, progressId };
      try {
        const prepared = await prepareSessionForRecipe(preparation, trialSession, frame, {
          catalog, methods: hello.methods, processVersions: hello.process_versions,
          paramOverrides: { preview_long_edge: SAMPLE_EDGE }, progressId,
          assertCurrent() { if (!active()) throw Error(t('filmTrials.cancelled')); },
        });
        if (!active()) throw Error(t('filmTrials.cancelled'));
        return await hostPort().renderView(trialSession, region ? 'full' : 'live', {
          profile_roots: prepared.profileRoots,
          adjustments: frame.adjustments, geometry: frame.geometry, source_geometry: prepared.sourceGeometry,
          process_version: prepared.processVersion, params: prepared.params,
          display, long_edge: region ? 0 : SAMPLE_EDGE, progress_id: progressId, generation: ++generation.current,
          ...(region ? { viewport_roi: region, format: 'rgba8', cache_display_frame: false } : {}),
        });
      } finally { job = null; }
    };
    const fill = async (recipeSidecar: Sidecar): Promise<Sample> => {
      const [item] = await captureExportFrames([selection], {
        path: selection, session: trialSession, sidecar: structuredClone(recipeSidecar),
        native: nativeSize ?? undefined, metadata, pair, pairInfo,
      }, catalog, gate, recalculate, () => !active(), settingsStore.getState(),
      instantCaptionSettings(),
      { development: settingsStore.getState().instantDevelopment, gloss: settingsStore.getState().instantGloss, paper: sidecar.border ?? settingsStore.getState().instantPaper });
      if (!active() || !item || 'error' in item) throw Error(item && 'error' in item ? item.error : t('filmTrials.cancelled'));
      const frame = item.frame;
      if (!frame.pair && !frame.scenePlacement && hello.methods?.includes('render_view')) {
        return { ...await render(frame), frame };
      }
      const recipe = { ...DEFAULT_RECIPES[0]!, colorSpace: display === 'display-p3' ? 'display-p3' as const : 'sRGB' as const, longEdge: SAMPLE_EDGE };
      const proof = await renderProof(recipe, item.frame, catalog, hello.methods, display, SAMPLE_EDGE, 1, {
        frameOptions: hello.frame_options, processVersions: hello.process_versions,
        cancelled: () => !active(), active: (value) => { job = value; },
      });
      if (!proof) throw Error(t('filmTrials.cancelled'));
      return proof;
    };
    // Cancelling the current RPC need not stop it immediately. A subsequent
    // candidate must wait before installing different parameters on the handle.
    async function run() {
      if (!active()) return;
      if (pending) {
        const tiles = await renderTrialPair(pending.pair, pending.region, render, active).catch(() => null);
        if (active()) setDetail(d => d === pending ? { ...pending, result: tiles ?? 'failed' } : d);
        return;
      }
      for (const recipe of new Set([pinned, candidate, ...visible.map((s) => s.recipe)])) {
        if (!active()) break;
        if (cache.current.has(recipe)) continue;
        let sample: Sample;
        try { sample = await fill(recipe); }
        catch (error) { sample = { error: error instanceof Error ? error.message : String(error) }; }
        if (!active()) break;
        cache.current.set(recipe, sample);
        setSamples(new Map(cache.current));
      }
    }
    jobs.current = jobs.current.then(run, run);
    return () => {
      obsolete = true;
      if (job && sameTrialHost(source, sessionStore.getState())) void hostPort().cancel(job.session, job.progressId).catch(() => {});
    };
  }, [trialSession, pinned, candidate, visible, selection, hello, sidecar, catalog, gate, nativeSize, metadata, pair, pairInfo, source, pending, preparation]);

  function label({ params }: Sidecar) {
    const film = catalog.stock(params.filmStock)?.name ?? params.filmStock;
    const paper = params.scanFilm ? t('filmTrials.directScan') : catalog.stock(params.printStock)?.name ?? params.printStock;
    return film + ' · ' + paper + (params.scanFilm ? '' : ' · ' + exposureLabel(params.printBrightnessStops));
  }

  function applyCandidate() {
    const current = sessionStore.getState();
    if (!ready || !canInspect(source, current) || (continuous && !canEditPhotoVariants(current))) {
      setApplyError(t('filmTrials.thePhotographOrLockedMaterialChangedReopen'));
      return;
    }
    const { filmStock, printStock, printBrightnessStops, scanFilm } = candidate.params;
    // One discrete edit, separated from slider drags on either side of Apply.
    undoBoundary();
    if (continuous) setParams(p => ({ ...p, filmStock, printStock, printBrightnessStops, scanFilm }));
    else if (mode === 'film') selectFilmStock(filmStock, true);
    else if (mode === 'strip') setParams(p => ({ ...p, printBrightnessStops }));
    else setParams(p => ({ ...p, printStock }));
    undoBoundary();
    close();
  }

  const ready = sameHost && !pending && !!a && !!b && paintedA === a && paintedB === b;
  const searchLabel = mode === 'paper' ? t('filmTrials.searchPapers') : t('filmTrials.searchFilms');
  return <>
      {openError && <div role="alert">{openError}</div>}
      <TrialComparison pair={comparison} detail={shown} change={setDetail} panels={[
        { label: label(pinned), sample: openError ? { error: openError } : a, painted: markA },
        { label: label(candidate), sample: openError ? { error: openError } : b, painted: markB },
      ]}>
        {mode !== 'strip' && <>
          <input type="search" className="stock-search" aria-label={searchLabel} placeholder={`${searchLabel}…`}
            value={query} onChange={(e) => { search(e.target.value); turn(0); }} />
          <button className="btn" disabled={page === 0} onClick={() => turn(page - 1)}>{t('filmTrials.previous')}</button>
          <button className="btn" disabled={(page + 1) * PAGE_SIZE >= options.length} onClick={() => turn(page + 1)}>{t('filmTrials.next')}</button>
        </>}
      </TrialComparison>
      <div className="trial-grid" data-trial-mode={mode}>
        {!visible.length && <span>{mode === 'paper' ? t('filmTrials.noMatchingPaper') : t('filmTrials.noMatchingFilm')}</span>}
        {visible.map((stock) => <button key={stock.id} data-testid={`film-trials-${mode === 'film' ? 'stock' : mode === 'paper' ? 'paper' : 'exposure'}-${stock.id}`} aria-label={stock.name} aria-pressed={stock.recipe === candidate} onClick={() => choose(stock.recipe)}>
          <div className="trial-image"><TrialImage sample={openError ? { error: openError } : samples.get(stock.recipe)} /></div>
          <span>{catalog.coverURL(stock.id) && <img src={catalog.coverURL(stock.id)!} alt="" />}{stock.name}</span>
        </button>)}
      </div>
      <div role="status" data-testid="film-trials-paper-change">{paperChangeNotice(trial, catalog)}</div>
      {(!sameHost || applyError) && <div role="alert">{applyError || t('filmTrials.thePhotographOrLockedMaterialChangedReopen')}</div>}
      <div className="dialog-actions">
        <button className="btn" disabled={!ready || !current || candidate === pinned}
          onClick={() => { if (ready && canInspect(source, sessionStore.getState())) pin(); }}>{t('filmTrials.pinBAsA')}</button>
        <Dialog.Close asChild><button className="btn" data-testid="film-trials-cancel">{t('canvas.cancel')}</button></Dialog.Close>
        <button className="btn primary" data-testid="film-trials-apply" disabled={!ready} onClick={applyCandidate}>{t('filmTrials.applyB')}</button>
      </div>
  </>;
}

export function FilmTrials() {
  const [open, setOpen] = useState(false);
  const ready = useSession((s) => !!s.selection && !!s.engineSession && !s.batchExporting && !s.developing &&
    !s.redecoding && !s.nativeSizePending && !!s.hello?.methods?.includes('render_proof'));
  useLayoutEffect(() => { if (!ready) setOpen(false); }, [ready]);
  return <Dialog.Root open={open && ready} onOpenChange={setOpen}>
    <Dialog.Trigger asChild><button className="btn trial-trigger" data-testid="film-trials-trigger" disabled={!ready}>{t('filmTrials.compareFilmsOnThisPhoto')}</button></Dialog.Trigger>
    {open && ready && <TrialSheet close={() => setOpen(false)} />}
  </Dialog.Root>;
}
