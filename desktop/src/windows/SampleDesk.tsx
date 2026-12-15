import { useEffect, useMemo, useState } from 'react';
import { findSamples, type SampleChange } from '@shared/samples';
import type { CatalogEntry } from '@shared/catalog';
import { isProject } from '@shared/creativeProject';
import { t } from '../i18n';
import { platform } from '../platform';
import { changeSamples, importPaths, libraryStore, loadVisibleThumbnails, useLibrary } from '../state/library';
import './sampleDesk.css';

const batch = 48;
const presets = ['style', 'lighting', 'backlit', 'window', 'pose', 'framing', 'makeup', 'scene', 'colour'] as const;

function usePreviews(entries: CatalogEntry[]) {
  const thumbs = useLibrary(s => s.thumbs);
  useEffect(() => {
    loadVisibleThumbnails(entries, 'samples');
    return () => loadVisibleThumbnails([], 'samples');
  }, [entries]);
  return thumbs;
}

export function LinkedReferences({ id, open }: { id: string; open: () => void }) {
  const entries = useLibrary(s => s.catalog.entries);
  const rows = useMemo(() => findSamples(entries, '', id), [entries, id]);
  const first = useMemo(() => rows.slice(0, 6), [rows]);
  const thumbs = usePreviews(first);
  return <button className="sample-strip" type="button" data-testid="project-references" onClick={open}>
    <strong>{t('samples.linked')} · {rows.length}</strong>
    {first.map(e => thumbs[e.path] && <img key={e.path} alt={e.name} src={thumbs[e.path]} />)}
    <span>{t('samples.go')} ›</span>
  </button>;
}

export function SampleDesk({ initial }: { initial?: string }) {
  const catalog = useLibrary(s => s.catalog);
  const selection = useLibrary(s => s.selection);
  const working = useLibrary(s => s.busy);
  const projects = catalog.collections.filter(isProject);
  const [filter, setFilter] = useState(initial ?? '');
  const [target, setTarget] = useState(initial ?? '');
  const [query, setQuery] = useState('');
  const [tag, setTag] = useState('');
  const [custom, setCustom] = useState('');
  const [chosen, pick] = useState<string[]>([]);
  const [page, setPage] = useState(0);
  const [large, show] = useState<CatalogEntry>();
  const [pending, setPending] = useState(false);
  const [note, setNote] = useState('');
  const all = useMemo(() => findSamples(catalog.entries), [catalog.entries]);
  const rows = useMemo(() => findSamples(all, tag, filter, query), [all, tag, filter, query]);
  const pages = Math.max(1, Math.ceil(rows.length / batch));
  const current = Math.min(page, pages - 1);
  const visible = useMemo(() => rows.slice(current * batch, (current + 1) * batch), [rows, current]);
  const thumbs = usePreviews(visible);
  const tags = [...new Set([...presets.map(p => t(`samples.${p}`)), ...all.flatMap(e => e.sample!.tags)])];
  const keys = new Set(chosen);
  const selected = rows.filter(r => keys.has(r.path));
  const paths = selected.map(e => e.path);
  const busy = pending || !!working;
  const disabled = busy || !selected.length;
  const choices = projects.map(c => <option key={c.id} value={c.id}>{c.name}</option>);
  function reset() { setPage(0); pick([]); setNote(''); }
  async function apply(change: SampleChange, list = paths) {
    if (!list.length || busy) return;
    setPending(true);
    try {
      await changeSamples(list, change);
      setNote(t('samples.addDone', { count: list.length }));
      if (change.action === 'remove' || change.action === 'unlink') pick([]);
    } catch (e) { setNote(String(e)); }
    finally { setPending(false); }
  }
  async function add(files: boolean) {
    if (busy) return;
    setPending(true);
    try {
      const source = files ? await platform().pickFiles(t('samples.files')) : selection;
      if (!source.length) return;
      if (files) await importPaths(source);
      const wanted = new Set(source.map(p => p.toLowerCase()));
      const list = libraryStore.getState().catalog.entries.filter(e => wanted.has(e.path.toLowerCase())).map(e => e.path);
      if (!list.length) return;
      await changeSamples(list, initial ? { action: 'link', projectId: initial } : { action: 'add' });
      reset(); setTag(''); setFilter(initial ?? ''); setQuery(''); pick(list);
      setNote(t('samples.addDone', { count: list.length }));
    } catch (e) { setNote(String(e)); }
    finally { setPending(false); }
  }
  return <div className="sample-desk" data-testid="samples">
    <div className="project-line">
      <button className="library-btn is-primary" data-testid="samples-files" disabled={busy} onClick={() => void add(true)}>{t('samples.files')}</button>
      <button className="library-btn" data-testid="samples-add" disabled={busy || !selection.length} onClick={() => void add(false)}>
        {t('samples.add', { count: selection.length })}</button>
      {initial && filter && all.length > 0 && <button className="library-btn" onClick={() => {
        reset(); setFilter(''); setTarget(initial); setTag(''); setQuery('');
      }}>{t('samples.browse')}</button>}
      <span role="status">{working || note}</span>
    </div>
    <div className="project-line">
      <input type="search" placeholder={t('samples.search')} aria-label={t('samples.search')} value={query}
        onChange={e => { reset(); setQuery(e.target.value); }} />
      <select aria-label={t('samples.all')} data-testid="samples-filter" value={tag} onChange={e => { reset(); setTag(e.target.value); }}>
        <option value="">{t('samples.all')} · {all.length}</option>
        <option value="*">{t('samples.none')}</option>
        {tags.map(x => <option key={x} value={x}>{x}</option>)}
      </select>
      <select aria-label={t('samples.filter')} data-testid="samples-project-filter" value={filter} onChange={e => {
        reset(); setFilter(e.target.value); if (e.target.value) setTarget(e.target.value);
      }}><option value="">{t('samples.every')}</option>{choices}</select>
    </div>
    <div className="sample-body">
      <section className="sample-cards">
        {!rows.length && <p>{t(all.length ? 'samples.noMatch' : 'samples.empty')}</p>}
        {visible.map(e => <div className="sample-card" data-selected={keys.has(e.path)} key={e.path}>
          <button type="button" data-testid="sample-card" aria-pressed={keys.has(e.path)} title={e.path}
            onClick={() => pick(keys.has(e.path) ? paths.filter(p => p !== e.path) : [...paths, e.path])}>
            {thumbs[e.path] ? <img src={thumbs[e.path]} alt="" /> : <div className="sample-placeholder" />}
            <strong>{keys.has(e.path) ? '✓ ' : ''}{e.name}</strong>
            <small>{e.sample!.tags.join(' · ') || t('samples.none')}</small>
            <small>{projects.filter(p => e.sample!.projects.includes(p.id)).map(p => p.name).join(' · ')}</small>
          </button>
          <button className="sample-zoom" aria-label={t('samples.more')} onClick={() => show(e)}>⤢</button>
        </div>)}
      </section>
      <aside className="sample-tools">
        <strong>{t('samples.count', { count: paths.length })}</strong>
        <div className="project-line">
          <button className="library-btn" disabled={!rows.length} onClick={() => pick(rows.map(e => e.path))}>{t('samples.select')}</button>
          <button className="library-btn" onClick={() => pick([])}>{t('samples.clear')}</button>
        </div>
        <small>{t('samples.tip')}</small>
        <div className="sample-tags">{tags.map(x => {
          const shared = !!selected.length && selected.every(e => e.sample!.tags.includes(x));
          return <button key={x} disabled={disabled} data-testid="sample-tag" aria-pressed={shared}
            title={t(shared ? 'samples.removeTag' : 'samples.assign')}
            onClick={() => void apply({ action: shared ? 'untag' : 'tag', tag: x })}>{x}</button>;
        })}</div>
        <form className="project-line" onSubmit={e => {
          e.preventDefault();
          if (!disabled && custom.trim() && custom.trim() !== '*') {
            void apply({ action: 'tag', tag: custom }); setCustom('');
          }
        }}>
          <input maxLength={64} value={custom} data-testid="sample-custom" placeholder={t('samples.tag')} aria-label={t('samples.tag')}
            onChange={e => setCustom(e.target.value)} />
          <button className="library-btn" disabled={disabled || !custom.trim()} aria-label={t('samples.assign')}>＋</button>
        </form>
        <select data-testid="sample-target" aria-label={t('samples.target')} value={target} onChange={e => setTarget(e.target.value)}>
          <option value="">{t('samples.target')}</option>{choices}
        </select>
        <div className="project-line">
          <button className="library-btn is-primary" data-testid="sample-link" disabled={disabled || !target}
            onClick={() => void apply({ action: 'link', projectId: target })}>{t('samples.link')}</button>
          <button className="library-btn" disabled={disabled || !selected.some(e => e.sample!.projects.includes(target))}
            onClick={() => void apply({ action: 'unlink', projectId: target })}>{t('samples.unlink')}</button>
        </div>
        <button className="library-btn" disabled={disabled} onClick={async () => {
          if (await platform().confirm(t('samples.drop'), t('samples.confirm'), 'warning')) await apply({ action: 'remove' });
        }}>{t('samples.drop')}</button>
      </aside>
    </div>
    {pages > 1 && <div className="project-line">
      <button className="library-btn" disabled={!current} onClick={() => setPage(current - 1)}>{t('samples.prev')}</button>
      {current + 1} / {pages}
      <button className="library-btn" disabled={current + 1 >= pages} onClick={() => setPage(current + 1)}>{t('samples.next')}</button>
    </div>}
    {large && <button className="sample-large" onClick={() => show(undefined)} aria-label={t('samples.close')}>
      <img src={thumbs[large.path]} alt={large.name} />{large.name} · {t('samples.close')}
    </button>}
  </div>;
}
