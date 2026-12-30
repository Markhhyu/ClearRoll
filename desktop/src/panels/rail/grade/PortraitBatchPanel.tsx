import { useEffect, useMemo } from 'react';
import { create } from 'zustand';
import { baseNameOf } from '@shared/catalog';
import type { AutoPortrait } from '@shared/portraitLight';
import { t } from '../../../i18n';
import { scanPortraits, applyPortraits, type PortraitBatch } from '../../../state/portraitBatch';
import { allowEditorBatch, useFlow } from '../../../state/photoFlow';
import { useLibrary } from '../../../state/library';
import { sessionStore, useSession } from '../../../state/session';

// Keep exclusions with their preview across panel remounts. A new scan
// creates a new checklist. The native revision guard still checks each row.
type Task = {
  batch?: PortraitBatch & { omit: string[] }; key?: string; pending?: boolean; progress?: string;
  stop?: AbortController; note?: string;
  lastWrite?: { paths: string[]; undo: Awaited<ReturnType<typeof applyPortraits>>['undo'] };
};
const useTask = create<Task>(() => ({}));
const update = useTask.setState;
const name = (path: string, reason: string) => baseNameOf(path) + ' · ' + reason;

export function PortraitBatchPanel({ options, disabled }: { options: AutoPortrait; disabled: boolean }) {
  const paths = useSession(s => s.picked);
  const source = useFlow(s => s.source);
  const filter = useFlow(s => s.filter);
  const entries = useLibrary(s => s.catalog.entries);
  const allowed = useMemo(() => allowEditorBatch(paths ?? [], filter, source, entries), [paths, filter, source, entries]);
  const task = useTask();
  useEffect(() => {
    if (allowed) return;
    task.stop?.abort();
    if (task.batch || task.key) update({ batch: undefined, key: undefined });
  }, [allowed, task.stop, task.batch, task.key]);
  if (!paths?.length || (paths.length < 2 && !task.pending && !task.lastWrite && !task.note)) return null;
  const key = JSON.stringify([paths, options]);
  const batch = allowed && key === task.key ? task.batch : undefined;
  const omit = batch?.omit ?? [];
  const chosen = batch?.rows.filter(r => !omit.includes(r.path)) ?? [];
  const busy = task.pending || disabled;
  async function run(action: 'preview' | 'apply' | 'undo') {
    if (useTask.getState().pending) return;
    const current = () => paths === sessionStore.getState().picked && allowEditorBatch(paths);
    if (action !== 'undo' && !current()) return;
    if (action === 'apply' && (!chosen.length || batch !== useTask.getState().batch)) return;
    update({ pending: true, note: '', progress: '' });
    try {
      if (action === 'preview') {
        const stop = new AbortController();
        update({ batch: undefined, key, stop });
        const result = await scanPortraits(paths, options, done => update({ progress: done + ' / ' + paths.length }), stop.signal);
        if (!stop.signal.aborted && current()) update({ batch: { ...result, omit: [] } });
      } else if (action === 'apply' || task.lastWrite) {
        const result = action === 'apply' ? await applyPortraits(chosen) : await task.lastWrite!.undo();
        const summary = 'changed' in result ? t('portrait.saved') + ' ' + result.changed : t('portrait.restore') + ' ' + result.restored;
        // The native swap can reject before writing or during readback.
        // Only a returned revision confirms a change and authorizes its undo.
        const note = [summary, ...(result.skipped.length ? [t('portrait.unconfirmed')] : []),
          ...result.skipped.map(r => name(r.path, r.reason)), ...result.warnings].join('\n');
        let lastWrite = task.lastWrite;
        if ('restored' in result) lastWrite = undefined;
        else if (result.changed) {
          const skipped = new Set(result.skipped.map(row => row.path));
          lastWrite = { paths: chosen.map(row => row.path).filter(path => !skipped.has(path)), undo: result.undo };
        }
        update({ batch: undefined, note, lastWrite });
      }
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      update({ note: action === 'preview' ? message : t('portrait.unconfirmed') + '\n' + message });
    } finally {
      update({ pending: false, stop: undefined });
    }
  }
  return <div style={{ display: 'grid', gap: 7, borderTop: '1px solid var(--border)', paddingTop: 8 }}>
    <strong>{t('portrait.batch')} · {paths.length}</strong>
    <span>{t(allowed ? 'portrait.batchHint' : 'flow.blocked')}</span>
    {task.pending ? <>
      <span role="status">{t('portrait.busyBatch')} {task.progress}</span>
      {task.stop && <button className="btn" onClick={() => task.stop?.abort()}>{t('portrait.cancel')}</button>}
    </> : paths.length > 1 && <button className="btn" disabled={busy || !allowed} data-testid="portrait-batch-scan"
      onClick={() => void run('preview')}>{t('portrait.review')}</button>}
    {batch && <>
      <span>{t('portrait.ready')} {chosen.length} · {t('portrait.skip')} {batch.skipped.length + omit.length}</span>
      <div style={{ overflowY: 'auto', maxHeight: 360 }}>
        {batch.rows.map(r => <label key={r.path} style={{ display: 'block', paddingBottom: 8 }}>
          <input type="checkbox" checked={!omit.includes(r.path)} disabled={busy}
            onChange={e => {
              if (batch !== useTask.getState().batch) return;
              const next = e.target.checked ? omit.filter(p => p !== r.path) : [...omit, r.path];
              update({ batch: { ...batch, omit: next } });
            }} />
          {baseNameOf(r.path)} · {r.report.amount}%
          <div style={{ display: 'flex', gap: 3, marginTop: 4 }}>
            <img alt={t('portrait.before')} width="49%" src={r.before} />
            <img alt={t('portrait.after')} width="49%" src={r.after} />
          </div>
        </label>)}
        {batch.skipped.map(r => <div key={r.path} style={{ overflowWrap: 'anywhere' }}>{name(r.path, r.reason)}</div>)}
      </div>
      {!!chosen.length && <button className="btn primary" disabled={busy || !allowed} data-testid="portrait-batch-apply"
        onClick={() => void run('apply')}>{t('portrait.apply')} · {chosen.length}</button>}
    </>}
    {task.note && <span role="status" style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{task.note}</span>}
    {task.lastWrite && <>
      <span>{t('portrait.undoScope')}</span>
      <div data-testid="portrait-batch-undo-paths" style={{ overflowWrap: 'anywhere', maxHeight: '7em', overflowY: 'auto' }}>
        {task.lastWrite.paths.map(path => <div key={path}>{path}</div>)}
      </div>
      <button className="btn" disabled={busy} onClick={() => void run('undo')} title={task.lastWrite.paths.join('\n')}>
        {t('portrait.undo')} · {task.lastWrite.paths.length}
      </button>
    </>}
  </div>;
}
