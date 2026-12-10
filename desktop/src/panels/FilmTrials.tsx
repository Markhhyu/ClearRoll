import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { decodeWire, isRawPath } from '@shared/whiteBalance';
import { pairSnapshotFor } from '@shared/pair';
import { fullDelta, jsonEqual, pickedFilmParams } from '@shared/params';
import { legacyProcessVersions, renderProcessVersion } from '@shared/sidecar';
import { paintOutput } from '../image/colorSpace';
import { captureExportFrames, renderProof, type ExportJob } from '../export/exporter';
import { clearPreparedSession, prepareSessionForRecipe } from '../export/recipePrep';
import { instantCaptionSettings } from '../export/captionSettings';
import { DEFAULT_RECIPES } from '../export/recipes';
import { hostPort } from '../ports/host';
import type { DisplayImage } from '@shared/displayImage';
import { tz } from '../i18n';
import { selectFilmStock, sessionStore, setParams, useSession, type SessionState } from '../state/session';
import { settingsStore } from '../state/settings';

type Sample = DisplayImage | { error: string };
type TrialMode = 'film' | 'paper';

function canComparePaper({ sidecar, catalog }: SessionState): boolean {
  const { filmStock, scanFilm, digitalIntermediate } = sidecar.params;
  return !sidecar.noFilm && !scanFilm && !digitalIntermediate && !catalog.isPositive(filmStock)
    && catalog.papers.some((paper) => catalog.canPrint(filmStock, paper.id));
}

function TrialImage({ sample }: { sample?: Sample }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    if (ref.current && sample && !('error' in sample)) paintOutput(ref.current, sample);
  }, [sample]);
  if (!sample) return <span role="status">{tz('Preparing…', '正在生成…')}</span>;
  if ('error' in sample) return <span className="trial-error" title={sample.error}>{sample.error}</span>;
  return <canvas ref={ref} />;
}

const PAGE_SIZE = 4;
const SAMPLE_EDGE = 800;

function TrialSheet({ close }: { close: () => void }) {
  const [source] = useState(() => sessionStore.getState());
  const [mode, changeMode] = useState<TrialMode>('film');
  const paperAvailable = canComparePaper(source);
  return <Dialog.Portal>
    <Dialog.Overlay className="dialog-overlay trial-overlay" />
    <Dialog.Content className="dialog trial-sheet" data-testid="film-trials-dialog" aria-describedby={undefined} onKeyDown={(e) => e.stopPropagation()}>
      <Dialog.Title>{tz('Film contact sheet', '胶片试片台')}</Dialog.Title>
      <div className="trial-tools" role="group" aria-label={tz('Compare material', '选择试片材料')}>
        <button type="button" className="btn" aria-pressed={mode === 'film'} onClick={() => changeMode('film')}>
          {tz('Compare films', '比较胶片')}
        </button>
        <button type="button" className="btn" aria-pressed={mode === 'paper'} disabled={!paperAvailable}
          title={paperAvailable ? undefined : tz('Choose a negative film and paper to compare papers.', '选择负片与相纸后才能比较相纸。')}
          onClick={() => changeMode('paper')}>
          {tz('Compare papers · lock film', '锁胶片比相纸')}
        </button>
      </div>
      <TrialSamples key={mode} mode={mode} source={source} close={close} />
    </Dialog.Content>
  </Dialog.Portal>;
}

function TrialSamples({ mode, source, close }: { mode: TrialMode; source: SessionState; close: () => void }) {
  const { sidecar, selection, catalog, gate, nativeSize, metadata, pair, pairInfo, hello } = source;
  const [trialSession, setTrialSession] = useState('');
  const [openError, setOpenError] = useState('');
  const [applyError, setApplyError] = useState('');
  useEffect(() => {
    if (!selection) return;
    // Rendering a candidate installs its stock on the supplied session.
    // Candidates must never share this handle with the editor.
    const params = { ...fullDelta(sidecar.params, gate, catalog), preview_long_edge: SAMPLE_EDGE };
    const opening = Promise.resolve().then(() => {
      const version = renderProcessVersion(sidecar, hello?.process_versions ?? legacyProcessVersions);
      return pair ? hostPort().openPair(selection, params, pairSnapshotFor(pair, sidecar.params), version)
        : hostPort().open(selection, params, decodeWire(sidecar.decode, isRawPath(selection)), version);
    });
    let closed = false;
    void opening.then(({ session }) => { if (!closed) setTrialSession(session); },
      (error: unknown) => { if (!closed) setOpenError(String(error)); });
    return () => {
      closed = true;
      void opening.then(({ session }) => {
        clearPreparedSession(hostPort(), session);
        return hostPort().close(session);
      }).catch(() => {});
    };
  }, [selection, sidecar, gate, catalog, pair, hello]);
  const initial = mode === 'paper' ? sidecar.params.printStock : sidecar.params.filmStock;
  const [pinned, pin] = useState(initial);
  const [candidate, choose] = useState(initial);
  const [query, search] = useState('');
  const [page, turn] = useState(0);
  const [samples, setSamples] = useState<Record<string, Sample>>({});
  const cache = useRef<Record<string, Sample>>({});
  const stocks = useMemo(() => {
    const q = query.trim().toLowerCase();
    const choices = mode === 'paper'
      ? catalog.papers.filter((paper) => catalog.canPrint(sidecar.params.filmStock, paper.id))
      : catalog.films;
    return choices.sort((a, b) => Number(b.id === initial) - Number(a.id === initial))
      .filter((stock) => stock.name.toLowerCase().includes(q) || stock.id.includes(q));
  }, [query, catalog, initial, mode, sidecar.params.filmStock]);
  const visible = useMemo(() => stocks.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE), [stocks, page]);
  useEffect(() => {
    if (!selection || !hello || !trialSession) return;
    let obsolete = false;
    let job: ExportJob | null = null;
    const recalculate = settingsStore.getState().recalculateEffectsAfterCrop;
    async function fill(id: string): Promise<Sample> {
      const trial = structuredClone(sidecar);
      if (mode === 'paper') {
        trial.params.printStock = id;
        if (id !== initial) {
          const packs = { ...trial.packs };
          const paperPack = catalog.stock(id)?.pack;
          if (paperPack) packs.print = paperPack;
          else delete packs.print;
          trial.packs = packs;
        }
      } else {
        trial.noFilm = false;
        trial.params = pickedFilmParams(trial.params, id, catalog, true);
      }
      const [item] = await captureExportFrames([selection!], {
        path: selection!, session: trialSession, sidecar: trial,
        native: nativeSize ?? undefined, metadata, pair, pairInfo,
      }, catalog, gate, recalculate, () => obsolete, settingsStore.getState(),
      instantCaptionSettings(),
      { development: settingsStore.getState().instantDevelopment, gloss: settingsStore.getState().instantGloss, paper: sidecar.border ?? settingsStore.getState().instantPaper });
      if (!item || 'error' in item) throw Error(item?.error ?? tz('Cancelled', '已取消'));
      const frame = item.frame;
      const display = source.displaySpace ?? 'srgb';
      if (!frame.pair && !frame.scenePlacement && hello?.methods?.includes('render_view')) {
        const progressId = 'film-trial-' + crypto.randomUUID();
        job = { session: trialSession, progressId };
        try {
          const prepared = await prepareSessionForRecipe(hostPort(), trialSession, frame, {
            catalog,
            methods: hello.methods,
            paramOverrides: { preview_long_edge: SAMPLE_EDGE },
            progressId,
            applyProfileRoots: true,
          });
          if (obsolete) throw Error(tz('Cancelled', '已取消'));
          return await hostPort().renderView(trialSession, 'live', {
            adjustments: frame.adjustments, geometry: frame.geometry, source_geometry: prepared.sourceGeometry,
            process_version: prepared.processVersion,
            params: prepared.params,
            display, long_edge: SAMPLE_EDGE, progress_id: progressId, generation: 1,
          });
        } finally { job = null; }
      }
      const recipe = { ...DEFAULT_RECIPES[0]!, colorSpace: display === 'display-p3' ? 'display-p3' as const : 'sRGB' as const, longEdge: SAMPLE_EDGE };
      const proof = await renderProof(recipe, item.frame, catalog, hello!.methods, display, SAMPLE_EDGE, 1, {
        frameOptions: hello!.frame_options, cancelled: () => obsolete, active: (value) => { job = value; },
      });
      if (!proof) throw Error(tz('Cancelled', '已取消'));
      return proof;
    }
    void (async () => {
      for (const id of new Set([pinned, candidate, ...visible.map((s) => s.id)])) {
        if (obsolete) break;
        if (cache.current[id]) continue;
        let sample: Sample;
        try { sample = await fill(id); }
        catch (error) { sample = { error: error instanceof Error ? error.message : String(error) }; }
        if (obsolete) break;
        cache.current[id] = sample;
        setSamples({ ...cache.current });
      }
    })();
    return () => {
      obsolete = true;
      if (job) void hostPort().cancel(job.session, job.progressId).catch(() => {});
    };
  }, [trialSession, pinned, candidate, visible, selection, hello, sidecar, catalog, gate, nativeSize, metadata, pair, pairInfo, source.displaySpace, initial, mode]);

  function label(id: string) {
    if (mode === 'paper') return (catalog.stock(sidecar.params.filmStock)?.name ?? sidecar.params.filmStock)
      + ' · ' + (catalog.stock(id)?.name ?? id);
    const params = pickedFilmParams(sidecar.params, id, catalog, true);
    const paper = params.scanFilm ? tz('Direct scan', '直接扫描') : catalog.stock(params.printStock)?.name ?? params.printStock;
    return (catalog.stock(id)?.name ?? id) + ' · ' + paper;
  }
  const ready = samples[candidate] && !('error' in samples[candidate]);
  const searchLabel = mode === 'paper' ? tz('Search papers', '搜索相纸') : tz('Search films', '搜索胶片');
  return <>
      {openError && <div role="alert">{openError}</div>}
      <div className="trial-compare">
        {[pinned, candidate].map((id, i) => <figure key={i}>
          <div className="trial-image"><TrialImage sample={openError ? { error: openError } : samples[id]} /></div>
          <figcaption>{i ? 'B' : 'A'} · {label(id)}</figcaption>
        </figure>)}
      </div>
      <div className="trial-tools">
        <input type="search" className="stock-search" aria-label={searchLabel} placeholder={`${searchLabel}…`}
          value={query} onChange={(e) => { search(e.target.value); turn(0); }} />
        <button className="btn" disabled={page === 0} onClick={() => turn(page - 1)}>{tz('Previous', '上一页')}</button>
        <button className="btn" disabled={(page + 1) * PAGE_SIZE >= stocks.length} onClick={() => turn(page + 1)}>{tz('Next', '下一页')}</button>
      </div>
      <div className="trial-grid">
        {!visible.length && <span>{mode === 'paper' ? tz('No matching paper', '没有匹配的相纸') : tz('No matching film', '没有匹配的胶片')}</span>}
        {visible.map((stock) => <button key={stock.id} data-testid={`film-trials-${mode === 'paper' ? 'paper' : 'stock'}-${stock.id}`} aria-label={stock.name} aria-pressed={stock.id === candidate} onClick={() => choose(stock.id)}>
          <div className="trial-image"><TrialImage sample={openError ? { error: openError } : samples[stock.id]} /></div>
          <span>{catalog.coverURL(stock.id) && <img src={catalog.coverURL(stock.id)!} alt="" />}{stock.name}</span>
        </button>)}
      </div>
      {applyError && <div role="alert">{applyError}</div>}
      <div className="dialog-actions">
        <button className="btn" disabled={!ready || candidate === pinned} onClick={() => pin(candidate)}>{tz('Pin B as A', '将 B 固定为 A')}</button>
        <Dialog.Close asChild><button className="btn" data-testid="film-trials-cancel">{tz('Cancel', '取消')}</button></Dialog.Close>
        <button className="btn primary" data-testid="film-trials-apply" disabled={!ready} onClick={() => {
          const current = sessionStore.getState();
          if (mode === 'paper') {
            if (current.selection !== selection || !canComparePaper(current) || current.sidecar.params.filmStock !== sidecar.params.filmStock
              || !jsonEqual(current.sidecar.packs?.film, sidecar.packs?.film)) {
              setApplyError(tz('The photograph or film changed. Reopen the contact sheet to compare papers.', '照片或胶片已变化，请重新打开试片台后再比较相纸。'));
              return;
            }
            setParams((p) => ({ ...p, printStock: candidate }));
          } else if (current.selection === selection) selectFilmStock(candidate, true);
          close();
        }}>{tz('Apply B', '采用 B')}</button>
      </div>
  </>;
}

export function FilmTrials() {
  const [open, setOpen] = useState(false);
  const ready = useSession((s) => !!s.selection && !!s.engineSession && !s.batchExporting && !s.developing && !s.redecoding && !!s.hello?.methods?.includes('render_proof'));
  return <Dialog.Root open={open && ready} onOpenChange={setOpen}>
    <Dialog.Trigger asChild><button className="btn trial-trigger" data-testid="film-trials-trigger" disabled={!ready}>{tz('Compare films on this photo…', '用这张照片试胶片…')}</button></Dialog.Trigger>
    {open && ready && <TrialSheet close={() => setOpen(false)} />}
  </Dialog.Root>;
}
