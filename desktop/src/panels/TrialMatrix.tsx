import * as Dialog from '@radix-ui/react-dialog';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { Point } from '@shared/geometry';
import { sidecarProcessVersion, type PackRef, type Sidecar } from '@shared/sidecar';
import { t } from '../i18n';
import { dimTrial } from '../image/trialLight';
import { baseName } from '../platform';
import { HostCallError } from '../ports/host';
import { flowScope, flowStore, useFlow } from '../state/photoFlow';
import { sessionStore, useSession } from '../state/session';
import { matrixRecipe, matrixSelection, switchRow, trialPapers, type Column, type Rows } from './matrixPlan';
import { matrixCurrent, matrixDetail, matrixRound, matrixUnchanged, printMatrix, startMatrix, type MatrixRound, type MatrixRow } from './matrixSession';
import { TrialComparison, TrialImage, type TrialDetail } from './TrialComparison';
import type { TrialSample } from './trialDetail';
import './trialMatrix.css';

type Queue = (task: () => Promise<void>, failed: (error: unknown) => void) => void;
type WorkerIssue = 'busy' | 'unavailable' | 'interrupted';
const columns = [0, 1] as const;
const paper = (column: Column) => trialPapers[column].split('_')[1]!;
const ev = (value: number) => (value > 0 ? '+' : '') + value.toFixed(2);
const offset = (row: MatrixRow) => row.light && t('matrix.offsets', { left: ev(row.light[0]), right: ev(row.light[1]) });
const version = (pin?: PackRef) => pin ? ' · ' + pin.id + ' ' + pin.version : '';

function visiblePair(row: MatrixRow, matched: boolean): MatrixRow['samples'] {
  const cell = (i: Column) => {
    const sample = row.samples[i];
    return matched && row.light && !('error' in sample) ? dimTrial(sample, row.light[i]) : sample;
  };
  return [cell(0), cell(1)];
}

function InspectRow({ round, rows, index, samples, matched, lastPoint, remember, queue, expire, select }: {
  round: MatrixRound; rows: MatrixRow[]; index: number; samples: MatrixRow['samples']; matched: boolean;
  lastPoint?: Point; remember: (path: string, point: Point) => void;
  queue: Queue; expire: () => void; select: (index: number | null) => void;
}) {
  const row = rows[index]!;
  const [detail, setDetail] = useState<TrialDetail | null>(null);
  const change = useCallback((next: TrialDetail | null) => {
    if (next) remember(row.path, next.point);
    setDetail(next);
  }, [remember, row.path]);
  const pending = detail?.result === 'pending' ? detail : null;
  useEffect(() => {
    if (!pending) return;
    const controller = new AbortController(), { signal } = controller;
    queue(async () => {
      if (signal.aborted) return;
      const tiles = await matrixDetail(round, row, pending.region, signal).catch(() => null);
      if (!await matrixUnchanged(round, rows, signal)) {
        if (!signal.aborted) expire();
        return;
      }
      setDetail(old => old === pending ? { ...old, result: tiles ?? 'failed' } : old);
    }, () => { if (!signal.aborted) expire(); });
    return () => controller.abort();
  }, [pending, round, rows, row, queue, expire]);

  const shown = useMemo<TrialDetail | null>(() => {
    if (!matched || !row.light || !detail || typeof detail.result !== 'object') return detail;
    return { ...detail, result: [dimTrial(detail.result[0], row.light[0]), dimTrial(detail.result[1], row.light[1])] };
  }, [matched, row.light, detail]);
  const panel = (column: Column) => ({ sample: samples[column], label: paper(column) +
    (matched && row.light ? ' · ' + ev(row.light[column]) + ' EV' : '') });
  return <div className="matrix-inspect" data-testid="matrix-inspect">
    <div className="matrix-nav">
      <button className="btn" data-testid="matrix-back" onClick={() => select(null)}>← {t('matrix.back')}</button>
      {rows.map((item, i) => <button key={item.path} className="btn" title={item.path} aria-pressed={i === index}
        disabled={item.samples.some(sample => 'error' in sample)} data-testid={'matrix-focus-' + i}
        onClick={() => select(i)}>{i + 1} · {baseName(item.path)}</button>)}
    </div>
    <TrialComparison panels={[panel(0), panel(1)]} pair={row.pair} detail={shown} change={change} lastPoint={lastPoint}>
      {!row.pair && <span>{t('matrix.noNative')}</span>}
    </TrialComparison>
  </div>;
}

function Differences({ round, rows, column }: { round: MatrixRound; rows: MatrixRow[]; column: Column }) {
  const catalog = round.editor.catalog, source = rows[0]!.document!.photo;
  const name = (id: string) => catalog.stock(id)?.name || id;
  const recipe = (photo: Sidecar) => name(photo.params.filmStock) + version(photo.packs?.film)
    + ' / ' + name(photo.params.printStock) + version(photo.packs?.print);
  return <section className="matrix-diff" data-testid="matrix-differences" aria-live="polite">
    {rows.map(row => {
      const before = row.document!.photo;
      const after = matrixRecipe(before, source, column, catalog)!;
      const same = before.params.filmStock === after.params.filmStock && before.params.printStock === after.params.printStock &&
        version(before.packs?.film) === version(after.packs?.film) && version(before.packs?.print) === version(after.packs?.print);
      const describe = (photo: Sidecar) => recipe(before) !== recipe(after) ? recipe(photo)
        : recipe(photo) + ' (' + photo.params.filmStock + ' / ' + photo.params.printStock + ')';
      return <div key={row.path}><b>{baseName(row.path)}</b> · {same ?
        t('matrix.noChanges') : describe(before) + ' → ' + describe(after)}</div>;
    })}
    <p>{t('matrix.kept')}</p>
  </section>;
}

function MatrixSheet({ round, restart, queue }: { round: MatrixRound; restart: (paths: Rows) => void; queue: Queue }) {
  const [rows, setRows] = useState<MatrixRow[]>([]);
  const [finished, setFinished] = useState<MatrixRound | null>(null);
  const complete = !!finished;
  const [workerIssue, setWorkerIssue] = useState<WorkerIssue | null>(null);
  const [expired, setExpired] = useState(false);
  const [matched, match] = useState(false);
  const [index, inspect] = useState<number | null>(null);
  const [review, show] = useState<Column | null>(null);
  const [checking, check] = useState(false);
  const [seen, setSeen] = useState<(TrialSample | undefined)[]>([]);
  const [points, setPoints] = useState(() => new Map<string, Point>());
  const remember = useCallback((path: string, point: Point) => {
    setPoints(previous => new Map(previous).set(path, point));
  }, []);
  const lifetime = useRef<AbortSignal | null>(null);
  const expire = useCallback(() => setExpired(true), []);
  const flow = useFlow(s => s);
  const picked = useSession(s => s.picked);
  const live = useSession(() => matrixCurrent(round));
  const valid = live && flow.source === round.pinned && !expired && !workerIssue;
  const scope = useMemo(() => matrixSelection(flowScope({ ...round.editor, picked }, undefined, flow)), [flow, picked, round]);
  const choices = useMemo(() => [...new Set([...scope.choices, ...round.paths])], [scope, round]);
  useLayoutEffect(() => {
    if (!valid) { expire(); return; }
    const controller = new AbortController(), { signal } = controller;
    lifetime.current = signal;
    let opened: MatrixRound | undefined;
    let stopped = false;
    const failed = (error?: unknown) => {
      if (signal.aborted || stopped) return;
      stopped = true;
      const occupied = error instanceof HostCallError && error.method === 'trial_begin' && error.code === 'busy';
      // A notification can precede a rejected handshake. The first event
      // belongs to this attempt, and only a validated worker started a round.
      setWorkerIssue(opened?.worker ? 'interrupted' : occupied ? 'busy' : 'unavailable');
    };
    queue(async () => {
      if (signal.aborted) return;
      opened = await startMatrix(round, signal, failed);
      if (signal.aborted || stopped) return;
      const result = await printMatrix(opened, signal, setRows);
      if (signal.aborted || stopped) return;
      if (!result) expire();
      else setFinished(opened);
    }, failed);
    return () => {
      controller.abort();
      queue(async () => { await opened?.worker?.release(); }, failed);
    };
  }, [queue, round, valid, expire]);

  const painted = useMemo(() => Array.from({ length: 6 }, (_, i) => (sample?: TrialSample) => {
    setSeen(previous => {
      if (previous[i] === sample) return previous;
      const next = previous.slice();
      next[i] = sample;
      return next;
    });
  }), []);
  const images = useMemo(() => rows.map(row => visiblePair(row, matched)), [rows, matched]);
  const ready = valid && complete && index === null && images.length === 3 &&
    images.flat().every((sample, i) => !('error' in sample) && seen[i] === sample);
  useLayoutEffect(() => { if (!ready) show(null); }, [ready]);

  const recheck = useCallback((column: Column | null) => {
    if (!valid || !complete || checking || !lifetime.current) return;
    const signal = lifetime.current;
    show(null);
    check(true);
    queue(async () => {
      const same = await matrixUnchanged(round, rows, signal);
      if (signal.aborted) return;
      check(false);
      if (same) show(column);
      else expire();
    }, expire);
  }, [checking, complete, expire, queue, round, rows, valid]);
  useEffect(() => {
    const refresh = () => recheck(null);
    window.addEventListener('focus', refresh);
    return () => window.removeEventListener('focus', refresh);
  }, [recheck]);

  function reviewColumn(column: Column) {
    if (!ready || checking) return;
    if (review === column) show(null);
    else recheck(column);
  }
  function selectRow(next: number | null) {
    if (index !== next) recheck(null);
    inspect(next);
  }
  const photo = rows[0]?.document?.photo;
  const film = photo && round.editor.catalog.stock(photo.params.filmStock);
  const status = checking ? t('matrix.checking') : !complete ? t('matrix.wait', { count: rows.length })
    : ready ? t('matrix.ready') : t('matrix.incomplete');
  return <Dialog.Portal>
    <Dialog.Overlay className="dialog-overlay trial-overlay" />
    <Dialog.Content className="dialog trial-matrix" data-testid="trial-matrix" aria-describedby={undefined}
      onKeyDown={e => e.stopPropagation()}>
      <header>
        <div>
          <Dialog.Title>{t('matrix.title')} <span>{t('matrix.readOnly')}</span></Dialog.Title>
          <div className="matrix-scope" data-testid="matrix-scope" title={t('matrix.scopeHint')}>
            {t('matrix.scope', { rows: round.paths.length, selected: scope.selected, visible: scope.visible, writable: scope.writable })}
          </div>
        </div>
        {film && valid && <span data-testid="matrix-negative">{t('matrix.negative', { name: film.name })}{version(film.pack)}</span>}
        {valid && <div className="matrix-light" title={t('matrix.explain')}>
          <button className="btn" data-testid="matrix-original" aria-pressed={!matched}
            onClick={() => match(false)}>{t('matrix.original')}</button>
          <button className="btn" data-testid="matrix-match" aria-pressed={matched}
            disabled={!complete || !rows.every(item => item.light) || checking} onClick={() => match(true)}>{t('matrix.match')}</button>
        </div>}
        <Dialog.Close asChild><button className="btn matrix-close" aria-label={t('matrix.close')} data-testid="matrix-close">×</button></Dialog.Close>
      </header>
      {!valid ? <div role="alert" className="matrix-invalid" data-reason={workerIssue ?? 'changed'}>
        {t(`matrix.${workerIssue ?? 'changed'}`)}
      </div>
        : index !== null && finished ? <InspectRow key={index} round={finished} rows={rows} index={index} samples={images[index]!}
          matched={matched} lastPoint={points.get(round.paths[index]!)} remember={remember} queue={queue} expire={expire} select={selectRow} />
        : <>
          <div className="matrix-table">
            <div className="matrix-heading"><span />
              {columns.map(i => <strong key={i}>{t('matrix.paper', { id: paper(i) })}</strong>)}
            </div>
            {round.paths.map((path, i) => {
              const row = rows[i], sc = row?.document?.photo;
              const label = i === 0 ? t('matrix.style') : t('matrix.photo', { row: i + 1 });
              return <div className="matrix-row" key={path} data-testid={'matrix-row-' + i}>
                <div className="matrix-info">
                  <label>{label}
                    <select value={path} title={path} data-testid={'matrix-select-' + i} disabled={checking}
                      onChange={e => restart(switchRow(round.paths, i, e.target.value))}>
                      {choices.map((item, n) => <option key={item} value={item}>{n + 1} · {baseName(item)}</option>)}
                    </select>
                  </label>
                  {sc && <span>PV{sidecarProcessVersion(sc)} · {ev(sc.params.printBrightnessStops)} EV</span>}
                  {matched && row && <span data-testid={'matrix-offset-' + i}>{offset(row)}</span>}
                  <button className="btn" disabled={!complete || checking || !row || row.samples.some(sample => 'error' in sample)}
                    onClick={() => selectRow(i)} data-testid={'matrix-inspect-' + i}>{t('matrix.inspect')}</button>
                </div>
                {columns.map(j => <div key={j} className="trial-image" data-testid={'matrix-cell-' + i + '-' + j}>
                  <TrialImage sample={images[i]?.[j]} painted={painted[2 * i + j]} />
                </div>)}
              </div>;
            })}
          </div>
          <footer>
            <span data-testid="matrix-status" role="status">{status}</span>
            {complete && !ready && <button className="btn" onClick={() => restart(round.paths)}>{t('libraryView.retry')}</button>}
            {columns.map(i => <button key={i} className="btn" disabled={!ready || checking} aria-pressed={review === i}
              data-testid={'matrix-review-' + i} onClick={() => reviewColumn(i)}>{t('matrix.review', { paper: paper(i) })}</button>)}
          </footer>
          {ready && review !== null && <Differences column={review} rows={rows} round={round} />}
        </>}
    </Dialog.Content>
  </Dialog.Portal>;
}

export function TrialMatrix() {
  const multiple = useSession(s => s.frames?.length >= 3);
  const ready = useSession(s => multiple && !!s.selection && !!s.engineSession && s.tool === 'select' && s.badge === 'full' &&
    !s.softProof.enabled && !s.pair && !s.nativeSizePending && !s.redecoding && !s.developing && !s.batchExporting &&
    !s.externalEditConflict && !!s.hello?.methods?.includes('render_view'));
  const [active, setActive] = useState<{ id: number; round: MatrixRound } | null>(null);
  const [tooFew, warn] = useState(false);
  const sequence = useRef(0);
  const jobs = useRef(Promise.resolve());
  // A cancelled GPU request may finish later. Wait for session close before
  // the next row, retry or a quick reopen starts decoding another photograph.
  const queue = useCallback<Queue>((task, failed) => {
    jobs.current = jobs.current.then(task).catch(failed);
  }, []);
  const start = (paths: Rows) => setActive({ id: ++sequence.current, round: matrixRound(paths) });
  if (!multiple && !active) return null;
  return <Dialog.Root open={!!active} onOpenChange={open => {
    if (!open) { setActive(null); return; }
    const { rows } = matrixSelection(flowScope(sessionStore.getState(), undefined, flowStore.getState()));
    warn(!rows);
    if (rows) start(rows);
  }}>
    <Dialog.Trigger asChild><button className="btn trial-trigger" data-testid="trial-matrix-trigger" disabled={!ready}>
      {t('matrix.open')}
    </button></Dialog.Trigger>
    {tooFew && <p role="status">{t('matrix.none')}</p>}
    {active && <MatrixSheet key={active.id} round={active.round} restart={start} queue={queue} />}
  </Dialog.Root>;
}
