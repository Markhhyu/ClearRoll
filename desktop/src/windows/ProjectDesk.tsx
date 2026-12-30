import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { FILTERS_DEFAULT } from '@shared/catalog';
import { isProject, type FinishedPhoto, type ProjectCollection, type ProjectTarget } from '@shared/creativeProject';
import { decodeSidecar, newSidecar, ORIGINAL_VARIANT_ID, type Sidecar } from '@shared/sidecar';
import { t } from '../i18n';
import { baseName, platform } from '../platform';
import { catalogPort } from '../ports/catalog';
import { assignProjectPhotos, deleteCollectionById, openSelection, removeSelectionFromCollection,
  holdProjectForm, saveProject, setFilters, useLibrary } from '../state/library';
import { selectPhotoVariant, sessionStore, useSession } from '../state/session';
import { sameReceipt } from '@shared/outputIdentity';
import { useOutputReview, type ReviewStatus } from './useOutputReview';
import { CHANNELS } from '@shared/publication';
import { PostDesk, publicationLabel } from './PostDesk';
import { LinkedReferences, SampleDesk } from './SampleDesk';
import { type ImportedPlan, PlanFiles, PlanPreview } from './PlanFiles';
import './projectDesk.css';

export function ProjectPicker({ target, onChange, disabled }: {
  target?: ProjectTarget; onChange: (value?: ProjectTarget) => void; disabled: boolean;
}) {
  const projects = useLibrary((s) => s.catalog.collections).filter(isProject);
  if (!projects.length) return null;
  return <label className="library-import-format">
    {t('project.title')}
    <select disabled={disabled} data-testid="project-import" value={target?.shotId ?? ''}
      onChange={(e) => {
        const shotId = e.target.value;
        const project = projects.find((c) => c.project.shots.some((s) => s.id === shotId));
        onChange(project ? { projectId: project.id, shotId } : undefined);
      }}>
      <option value="">{t('project.none')}</option>
      {projects.map((c) => <optgroup label={c.name} key={c.id}>
        {c.project.shots.map((s) => <option key={s.id} value={s.id}>{c.name} · {s.title}</option>)}
      </optgroup>)}
    </select>
  </label>;
}

function Plan({ existing, draft, onSaved }: { existing?: ProjectCollection; draft?: ImportedPlan; onSaved: (id: string) => void }) {
  const [preview, toggle] = useState(false);
  const [restore, setRestore] = useState(true);
  const [name, setName] = useState(draft?.name ?? existing?.name ?? '');
  const [brief, setBrief] = useState(draft?.brief ?? existing?.project.brief ?? '');
  const [shots, setShots] = useState<{ id?: string; title: string }[]>(draft ? (draft.shots.length ? draft.shots.map(title => ({ title })) : [{ title: t('samples.general') }]) : existing?.project.shots ?? [{ title: '' }]);
  const [invalid, setInvalid] = useState(false);
  const [busy, setBusy] = useState(false);
  return <form className="project-plan" onSubmit={async (event) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    const id = await saveProject(name, brief, shots, existing?.id, restore ? draft?.references : []).catch(() => null);
    if (id) onSaved(id);
    else { setInvalid(true); setBusy(false); }
  }}>
    <label>{t('project.name')}<input autoFocus required data-testid="project-name" value={name} onChange={(e) => setName(e.target.value)} /></label>
    <div className="project-line"><strong>{t('samples.summary')}</strong>
      <button type="button" className="library-btn" onClick={() => toggle(!preview)}>{t(preview ? 'samples.edit' : 'samples.preview')}</button>
    </div>
    {preview ? <PlanPreview text={brief} /> : <textarea rows={6} placeholder={t('project.brief')} aria-label={t('samples.summary')}
      data-testid="project-brief" value={brief} onChange={e => setBrief(e.target.value)} />}
    <small>{t('samples.newHint')}</small>
    {!!draft?.references.length && <div><label><input type="checkbox" checked={restore} onChange={e => setRestore(e.target.checked)} />
      {t('samples.restore', { count: draft.references.length })}</label></div>}
    <strong>{t('project.shot')}</strong>
    {shots.map((shot, i) => <label key={shot.id ?? i} className="project-line">
      {i + 1}
      <input placeholder={t('project.example')} value={shot.title} data-testid="project-shot"
        onChange={(e) => setShots(shots.map((s, j) => i === j ? { ...s, title: e.target.value } : s))} />
    </label>)}
    {invalid && <div role="alert">{t('project.untitled')}</div>}
    <div className="project-line">
      <button type="button" className="library-btn" onClick={() => setShots([...shots, { title: '' }])}>＋ {t('project.addShot')}</button>
      <button className="library-btn is-primary" data-testid="project-save" disabled={busy}>{t('project.save')}</button>
    </div>
    <p>{t('project.hint')}</p>
  </form>;
}

type PathStatus = 'checking' | 'pathFound' | 'pathError' | 'revealError';

function ProjectOutput({ photo, grade, content, refresh }: {
  photo: FinishedPhoto; grade: string; content: ReviewStatus; refresh: () => void;
}) {
  const [status, setStatus] = useState<PathStatus>();
  const pending = useRef<AbortController | null>(null);
  // Stop before opening the folder if a filter, selection or newer receipt
  // has removed this row while the platform was checking the path.
  useLayoutEffect(() => () => pending.current?.abort(), []);
  const check = async (reveal: boolean) => {
    if (pending.current) return;
    const request = new AbortController();
    pending.current = request;
    setStatus('checking');
    refresh();
    let next: PathStatus = 'pathError';
    try {
      const exists = await platform().pathExists(photo.path);
      if (request.signal.aborted) return;
      if (exists) {
        if (reveal) {
          next = 'revealError';
          await platform().reveal(photo.path);
        }
        next = 'pathFound';
      }
    } catch {
      // A failed existence check and a failed shell action need different messages.
    } finally {
      if (!request.signal.aborted) setStatus(next);
      pending.current = null;
    }
  };
  const busy = status === 'checking';
  return <div className="project-output-item">
    <button className="project-row" title={photo.path} data-testid="project-output" data-content-status={content} disabled={busy}
      aria-label={t('exportPage.showInFolder') + ' · ' + photo.path} onClick={() => void check(true)}>
      <strong>{baseName(photo.path)} ↗</strong>
      <small>{photo.path}</small>
      {content === 'matched' ? <small data-testid="project-publication">{publicationLabel(photo.publishedOn)}</small>
        : <small>{t(`project.${content}`)}</small>}
      <small>{grade}</small>
      <small>{photo.width} × {photo.height} · {new Date(photo.exportedAt).toLocaleString()}</small>
    </button>
    <div className="project-line">
      <button className="library-btn" disabled={busy} data-testid="project-check" onClick={() => void check(false)}
        aria-label={t('project.checkPath') + ' · ' + photo.path}>{t('project.checkPath')}</button>
      {status && <small role="status">{t(`project.${status}`)}</small>}
    </div>
  </div>;
}

function Versions({ path, outputs, collection, open, review }: {
  review: ReturnType<typeof useOutputReview>;
  path: string; outputs: ProjectCollection['project']['outputs']; collection: ProjectCollection; open: (id?: string) => void }) {
  const active = useSession((s) => s.selection === path ? s.sidecar : null);
  const stocks = useSession((s) => s.catalog);
  const thumb = useLibrary((s) => s.thumbs[path]);
  const [preview, setPreview] = useState('');
  const [disk, setDisk] = useState<Sidecar | null>();
  useEffect(() => {
    let disposed = false;
    if (!thumb) void catalogPort().thumbRead(path).then((v) => {
      if (v && !disposed) setPreview('data:image/jpeg;base64,' + v);
    }).catch(() => undefined);
    if (!active) void platform().sidecarLoad(path).then((raw) => {
      if (!disposed) setDisk(raw ? decodeSidecar(raw) : newSidecar());
    }).catch(() => { if (!disposed) setDisk(null); });
    return () => { disposed = true; };
  }, [path, active, thumb]);
  const sidecar = active ?? disk;
  const doc = sidecar?.document;
  const current = doc?.activeVariantId ?? ORIGINAL_VARIANT_ID;
  const variants = doc?.variants ?? (sidecar ? [{ id: current, name: '', recipe: sidecar }] : []);
  const stock = (key?: string | null) => key ? stocks.stock(key)?.name ?? key : '';
  return <section className="project-versions">
    {(thumb || preview) && <img src={thumb || preview} alt="" />}
    <strong title={path}>{baseName(path)}</strong>
    <button className="library-btn is-primary" onClick={() => open()} data-testid="project-edit">{t('project.edit')}</button>
    <h3>{t('project.grades')} · {variants.length}</h3>
    {sidecar === null && <span role="alert">{t('project.error')}</span>}
    {variants.map((v) => {
      const recipe = v.id === current ? sidecar : v.recipe;
      return <button key={v.id} className="project-row" data-testid="project-grade" title={t('project.currentVersion')} onClick={() => open(v.id)}>
        {v.name || t('photoVersions.original')}{v.id === current && ' · ' + t('project.active')}
        <small>{recipe?.noFilm ? '' : stock(recipe?.params.filmStock)}</small>
      </button>;
    })}
    {doc?.snapshots.map((s) => <small key={s.id}>{s.name} · {doc.variants.find((v) => v.id === s.variantId)?.name || t('photoVersions.original')}</small>)}
    <h3>{t('project.outputs')} · {outputs.length}</h3>
    {!outputs.length && <small>{t('project.empty')}</small>}
    {outputs.map(o => <ProjectOutput key={JSON.stringify([o.path, o.exportedAt])} photo={o} content={review.status(o.path)} refresh={review.refresh}
      grade={[o.grade.name || t('photoVersions.original'), stock(o.grade.film), stock(o.grade.paper)].filter(Boolean).join(' · ')} />)}
    <button className="library-btn" onClick={async () => {
      if (await platform().confirm(t('project.remove'), t('project.detachHint'), 'warning')) {
        await removeSelectionFromCollection(collection.id, [path]);
      }
    }}>{t('project.remove')}</button>
  </section>;
}

function OutputHistory({ collection: { project }, review }: {
  collection: ProjectCollection; review: ReturnType<typeof useOutputReview>;
}) {
  const past = [...project.outputHistory ?? [], ...project.outputs.filter(o =>
    review.checked && review.status(o.path) !== 'matched').map(o => ({
      ...o, draftChannels: CHANNELS.filter(ch => project.drafts?.[ch]?.media.some(
        f => f.path === o.path && f.exportedAt === o.exportedAt)),
    }))];
  if (!past.length) return null;
  return <details data-testid="project-history">
    <summary>{t('project.history')} · {past.length}</summary>
    {past.map((o, index) => <p key={index} title={o.path}>
      {baseName(o.path)} · {o.grade.name || t('photoVersions.original')} · {new Date(o.exportedAt).toLocaleString()}
      <br />{publicationLabel(o.publishedOn)}
      {!!o.draftChannels?.length && <> · {t('project.draftLinks')} {o.draftChannels.map(c => t(`post.${c}`)).join(', ')}</>}
    </p>)}
  </details>;
}

function Board({ collection, onClose, onReferences }: { collection: ProjectCollection; onClose: () => void; onReferences: () => void }) {
  const { project, id } = collection;
  const entries = useLibrary((s) => s.catalog.entries);
  const selection = useLibrary((s) => s.selection);
  const lookup = useMemo(() => new Map(entries.map((e) => [e.path.toLowerCase(), e])), [entries]);
  const [selected, pick] = useState(selection.at(-1)?.toLowerCase());
  const [search, find] = useState('');
  const [filter, setFilter] = useState('');
  const review = useOutputReview(collection);
  const { files } = review;
  const verified = files.filter(o => review.status(o.path) === 'matched');
  useEffect(() => { if (!files.length) setFilter(''); }, [files.length]);
  const published = verified.filter((o) => o.publishedOn?.length).length;
  // Keep the same file versions as the media picker before filtering. A
  // collage can link several originals to one exact path and export time.
  const current = new Map(files.map(o => [o.path, o]));
  const q = search.trim().toLowerCase();
  const shown = project.outputs.filter((o) => {
    if (!sameReceipt(o, current.get(o.path))) return false;
    if (q && !o.source.includes(q) && !o.path.toLowerCase().includes(q)) return false;
    if (!filter) return true;
    if (review.status(o.path) !== 'matched') return false;
    if (filter === 'published') return o.publishedOn?.length;
    if (filter === 'unpublished') return !o.publishedOn?.length;
    return o.publishedOn?.some((ch) => ch === filter);
  });
  const counts = new Map<string, number>();
  for (const output of shown) counts.set(output.source, (counts.get(output.source) ?? 0) + 1);
  const shots = project.shots.map(s => ({ ...s, paths: s.paths.filter(p =>
    lookup.has(p) && (counts.has(p) || (!filter && (!q || p.includes(q))))) }));
  const visible = shots.flatMap(s => s.paths);
  const names = new Set<string>();
  const duplicates = new Set<string>();
  for (const p of visible) {
    const name = lookup.get(p)!.name.toLowerCase();
    if (names.has(name)) duplicates.add(name);
    names.add(name);
  }
  const key = selected && visible.includes(selected) ? selected : visible[0];
  const path = key && lookup.get(key)?.path;
  const browse = () => { setFilters({ ...FILTERS_DEFAULT, collectionId: id }); onClose(); };
  const open = async (version?: string) => {
    if (!path) return;
    browse();
    await openSelection([path], path);
    const s = sessionStore.getState();
    if (version && s.selection === path && version !== (s.sidecar.document?.activeVariantId ?? ORIGINAL_VARIANT_ID)) {
      await selectPhotoVariant(version);
    }
  };
  return <div className="project-board">
    <section>
      <h3>{t('project.originals')} · {collection.paths.length} · {t('project.outputs')} · {files.length}</h3>
      {!!files.length && <div className="project-line">
        <strong>{t('post.published')} {published} · {t('post.unpublished')} {verified.length - published}</strong>
        <select data-testid="project-publication-filter" aria-label={t('post.status')} value={filter}
          onChange={(e) => { setFilter(e.target.value); review.refresh(); }}>
          <option value="">{t('post.all')}</option>
          <option value="published">{t('post.published')}</option>
          <option value="unpublished">{t('post.unpublished')}</option>
          {CHANNELS.map((ch) => <option key={ch} value={ch}>{t(`post.${ch}`)}</option>)}
        </select>
      </div>}
      {!!files.length && verified.length < files.length && <p data-testid="project-unverified">
        {review.checked ? t('project.unverified') : t('project.checking')} · {files.length - verified.length}
      </p>}
      <OutputHistory collection={collection} review={review} />
      {project.brief && <PlanPreview text={project.brief} />}
      <LinkedReferences id={id} open={onReferences} />
      <div className="project-line">
        <input type="search" placeholder={t('project.find')} aria-label={t('project.find')} value={search} onChange={(e) => find(e.target.value)} />
        <button className="library-btn" disabled={!collection.paths.length} onClick={browse}>{t('project.browse')}</button>
      </div>
      {!collection.paths.length && <p>{t('project.hint')}</p>}
      {(q || filter) && !visible.length && <p>{t('project.noMatch')}</p>}
      {shots.map((shot, index) => (q || filter) && !shot.paths.length ? null : <article key={shot.id}>
        <div className="project-line">
          <strong>{index + 1} · {shot.title}</strong>
          <button className="library-btn" disabled={!selection.length} data-testid="project-link" onClick={async () => {
            const keys = new Set(selection.map((p) => p.toLowerCase()));
            if (project.shots.some((s) => s.id !== shot.id && s.paths.some((p) => keys.has(p)))
              && !await platform().confirm(t('project.shot'), t('project.move'))) return;
            await assignProjectPhotos({ projectId: id, shotId: shot.id }, selection);
            find('');
            setFilter('');
            pick(selection.at(-1)?.toLowerCase());
          }}>{t('project.link', { count: selection.length })}</button>
        </div>
        {shot.paths.map((p) => <button key={p} className="project-row" aria-pressed={p === key}
          data-testid="project-source" onClick={() => pick(p)} title={lookup.get(p)?.path}>
          {duplicates.has(lookup.get(p)!.name.toLowerCase()) ? lookup.get(p)!.path : lookup.get(p)!.name}
          {!!counts.get(p) && <small>{t('project.outputs')} · {counts.get(p)}</small>}
        </button>)}
      </article>)}
    </section>
    {path && <Versions key={path} path={path} review={review} collection={collection} outputs={shown.filter((o) => o.source === key)} open={open} />}
  </div>;
}

export function ProjectDesk({ initial, onClose }: { initial: string; onClose: () => void }) {
  const projects = useLibrary((s) => s.catalog.collections).filter(isProject);
  const selected = useLibrary((s) => s.selection.at(-1)?.toLowerCase());
  const error = useLibrary((s) => s.error);
  const [id, setId] = useState(() => (projects.find((c) => c.id === initial)
    ?? projects.find((c) => selected && c.paths.includes(selected)) ?? projects.at(-1))?.id);
  const [editing, edit] = useState(false);
  const [samples, sampleMode] = useState(initial === '@samples' ? 'all' : '');
  const [draft, setDraft] = useState<ImportedPlan>();
  const [typed, setTyped] = useState(false);
  const [posting, showPosts] = useState(false);
  const [dirty, setDirty] = useState(false);
  const leavePosts = async (close: boolean) => {
    if (dirty && !await platform().confirm(t('post.desk'), t('post.unsaved'), 'warning')) return;
    setDirty(false);
    showPosts(false);
    if (close) onClose();
  };
  const c = projects.find((item) => item.id === id);
  useEffect(() => {
    holdProjectForm(editing || !c || dirty);
    return () => holdProjectForm(false);
  }, [editing, c, dirty]);
  const choose = (next?: string) => { setId(next); edit(false); setDraft(undefined); setTyped(false); };
  return <Dialog.Root open onOpenChange={(value) => { if (!value) void leavePosts(true); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="library-modal-backdrop" />
      <Dialog.Content className="library-modal project-desk" aria-describedby={undefined}
        onInput={event => { if ((event.target as HTMLInputElement).type !== 'file' && !samples && !c && !draft) setTyped(true); }}
        data-testid="project-desk" onKeyDown={(e) => e.stopPropagation()} onPointerDownOutside={(e) => e.preventDefault()}>
        <header className="project-line">
          <Dialog.Title>{t(samples ? 'samples.title' : 'project.title')}</Dialog.Title>
          {samples ? <>
            {samples !== 'all' && <strong>{c?.name}</strong>}
            <button className="library-btn" data-testid="sample-back" onClick={() => sampleMode('')}>{t('samples.back')}</button>
          </> : <>
          {!posting && !editing && !draft && <PlanFiles key={id} current={c} onImport={async value => {
            if (typed && !await platform().confirm(t('samples.importMd'), t('samples.discard'), 'warning')) return;
            setId(undefined); setDraft(value); edit(false);
          }} />}
          {draft && <button className="library-btn" onClick={() => choose(projects.at(-1)?.id)}>{t('canvas.cancel')}</button>}
          {projects.length > 0 && <select disabled={posting} aria-label={t('project.title')} value={id ?? ''} onChange={(e) => choose(e.target.value)}>
            {!c && <option value="">{t('project.new')}</option>}
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>}
          {c && !editing && <button className="library-btn" data-testid="post-open"
            onClick={() => posting ? void leavePosts(false) : showPosts(true)}>{t(posting ? 'post.back' : 'post.desk')}</button>}
          {c && !posting && <button className="library-btn" onClick={() => choose()}>{t('project.new')}</button>}
          {c && !posting && <button className="library-btn" onClick={() => edit(!editing)}>{editing ? t('canvas.cancel') : t('project.change')}</button>}
          {c && editing && <button className="library-btn" onClick={async () => {
            if (await platform().confirm(t('project.delete'), t('project.confirm'), 'warning')) {
              await deleteCollectionById(c.id);
              choose(projects.find((p) => p.id !== id)?.id);
            }
          }}>{t('project.delete')}</button>}
          </>}
          <Dialog.Close className="library-btn" data-testid="project-close">{t('project.close')}</Dialog.Close>
        </header>
        {error && <span role="alert">{error}</span>}
        {samples ? <SampleDesk initial={samples === 'all' ? undefined : samples} />
          : c && posting ? <PostDesk key={c.id} collection={c} dirty={dirty} onDirty={setDirty} />
          : c && !editing ? <Board key={c.id} collection={c} onClose={onClose} onReferences={() => sampleMode(c.id)} />
          : <Plan key={draft ? 'md-import' : (id ?? '')} existing={c} draft={draft} onSaved={choose} />}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
