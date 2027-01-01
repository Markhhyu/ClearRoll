import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { HostImage } from '../ports/host';
import { useOutputReview } from './useOutputReview';
import type { FinishedPhoto, ProjectCollection } from '@shared/creativeProject';
import { CHANNELS, MOODS, moveMedia, postText, type Channel, type Mood, type PostDraft, type PostDrafts } from '@shared/publication';
import { t } from '../i18n';
import { baseName, platform } from '../platform';
import { type PostConflict, previewOutput, reloadPostDrafts, savePostDrafts, savePublication } from '../state/library';
import { useSession } from '../state/session';
import { suggestPost } from './postCopy';

export function publicationLabel(channels?: Channel[]) {
  return channels?.length
    ? [t('post.published'), ...channels.map((ch) => t(`post.${ch}`))].join(' · ')
    : t('post.unpublished');
}

const blank: PostDraft = { title: '', body: '', detail: '', tags: '', activity: '', media: [], mood: 'light' };

// The file picker only selects a catalog record. Paint decoded host pixels directly,
// without interpreting any DOM text as a URL or re-encoding the export as JPEG.
function OutputCanvas({ image, label }: { image: HostImage; label?: string }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    const pixels = new Uint8ClampedArray(image.data);
    ref.current?.getContext('2d')?.putImageData(new ImageData(pixels, image.width, image.height), 0, 0);
  }, [image]);
  return <canvas ref={ref} width={image.width} height={image.height}
    aria-label={label} aria-hidden={!label} data-testid={label ? 'post-preview' : 'post-tile'} />;
}

// Keep work bounded even for large batches. Render in order on the existing host.
type Invalidate = ReturnType<typeof useOutputReview>['invalidate'];
function LayoutPreview({ projectId, media, channel, onSelect, invalidate }: {
  invalidate: Invalidate;
  projectId: string; media: FinishedPhoto[]; channel: Channel; onSelect: (path: string) => void;
}) {
  const [images, setImages] = useState(() => new Map<string, HostImage>());
  const [page, go] = useState(0);
  const start = Math.min(page, Math.floor((media.length - 1) / 9)) * 9;
  useEffect(() => {
    let disposed = false;
    setImages(new Map());
    const load = async () => {
      for (const file of media.slice(start, start + 9)) {
        if (disposed) return;
        const image = await previewOutput(projectId, file, invalidate, 224).catch(() => null);
        if (!disposed && image) setImages((prev) => new Map(prev).set(file.path, image));
      }
    };
    void load();
    return () => { disposed = true; };
  }, [projectId, start, media, invalidate]);
  return <>
    <div className={'post-grid post-grid-' + channel} data-testid="post-layout">
      {media.slice(start, start + 9).map((file, index) => <button key={file.path} onClick={() => onSelect(file.path)}
        aria-label={baseName(file.path)} title={baseName(file.path)}>
        {images.has(file.path) && <OutputCanvas image={images.get(file.path)!} />}
        <span>{start + index + 1}</span>
      </button>)}
    </div>
    {media.length > 9 && <div className="project-line">
      <button className="library-btn" disabled={start === 0} onClick={() => go(start / 9 - 1)}>←</button>
      {start + 1}–{Math.min(media.length, start + 9)} / {media.length}
      <button className="library-btn" disabled={start + 9 >= media.length} onClick={() => go(start / 9 + 1)}>→</button>
    </div>}
  </>;
}

function ExportPreview({ projectId, file, invalidate, accept }: {
  projectId: string; file: FinishedPhoto; invalidate: Invalidate; accept?: () => void;
}) {
  const [image, setImage] = useState<HostImage | null>();
  useEffect(() => {
    let disposed = false;
    void previewOutput(projectId, file, invalidate).then((frame) => { if (!disposed) setImage(frame); })
      .catch(() => { if (!disposed) setImage(null); });
    return () => { disposed = true; };
  }, [projectId, file, invalidate]);
  return <>
    <div className="post-preview">
      {image ? <OutputCanvas image={image} label={baseName(file.path)} />
        : image === null ? t('post.missing') : '…'}
    </div>
    {image && accept && <button className="library-btn" data-testid="post-accept" onClick={accept}>
      {t('post.acceptVersion')}
    </button>}
  </>;
}

export function PostDesk({ collection, dirty, onDirty }: { collection: ProjectCollection; dirty: boolean; onDirty: (dirty: boolean) => void }) {
  const [channel, choose] = useState<Channel>('rednote');
  const [drafts, setDrafts] = useState<PostDrafts>(collection.project.drafts ?? {});
  useEffect(() => {
    if (!dirty) setDrafts(collection.project.drafts ?? {});
  }, [collection.project.drafts, dirty]);
  const [notice, notify] = useState('');
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const [conflict, setConflict] = useState<PostConflict>();
  const [planned, setPlanned] = useState<Partial<Record<Channel, PostDraft['media']>>>({});
  const [focus, setFocus] = useState('');
  const stocks = useSession((s) => s.catalog);
  const review = useOutputReview(collection);
  const { files: receipts, status } = review;
  const saved = drafts[channel] ?? blank;
  const files = useMemo(() => receipts.filter(o => status(o.path) === 'matched'), [receipts, status]);
  const byPath = useMemo(() => new Map(files.map(o => [o.path, o])), [files]);
  // Keep unavailable references in storage, but never present them as current files.
  const visible = useCallback((f: PostDraft['media'][number]) => byPath.get(f.path)?.exportedAt === f.exportedAt, [byPath]);
  const active = useMemo(() => saved.media.filter(visible), [saved.media, visible]);
  const layout = useMemo(() => active.map(f => byPath.get(f.path)!), [active, byPath]);
  const draft = { ...saved, media: active };
  const selected = new Set(draft.media.map((f) => f.path));
  const current = useMemo(() => new Map(receipts.map(o => [o.path, o.exportedAt])), [receipts]);
  const outdated = (ref: PostDraft['media'][number]) => current.get(ref.path) !== ref.exportedAt;
  const pending = CHANNELS.find(ch => drafts[ch]?.media.some(outdated));
  const replacement = saved.media.find(outdated);
  // A focus check can invalidate a photo before the first save attempt. Do
  // not promote another cover or allow a reorder to move the hidden slot.
  const lost = planned[channel]?.some(f => !visible(f));
  const held = dirty && (failed || !!pending || !!lost);
  const preview = files.find(o => o.path === focus) ?? files.find(o => o.path === replacement?.path)
    ?? files.find(o => o.path === draft.media[0]?.path) ?? files[0];
  const marked = preview?.publishedOn?.includes(channel);
  const platformName = t(`post.${channel}`);
  const record = async (media: PostDraft['media'], published: boolean) => {
    setSaving(true);
    try {
      const ok = await savePublication(collection.id, media, channel, published);
      if (!ok) review.refresh();
      notify(t(ok ? 'post.recorded' : 'post.fail'));
    } finally { setSaving(false); }
  };
  const patch = (change: Partial<PostDraft>) => {
    notify('');
    onDirty(true);
    // Track only photos the user could see, but edit the full stored order.
    if (change.media || !planned[channel]) setPlanned({ ...planned, [channel]: change.media?.filter(visible) ?? active });
    setDrafts({ ...drafts, [channel]: { ...saved, ...change } });
  };
  const move = (from: number, to: number) => {
    const reordered = moveMedia(active, from, to);
    let next = 0;
    // Fill only visible slots. A missing cover keeps its place until verified.
    patch({ media: saved.media.map(f => visible(f) ? reordered[next++]! : f) });
  };
  const generate = async () => {
    if ((draft.title || draft.body || draft.tags)
      && !await platform().confirm(t('post.generate'), t('post.replace'))) return;
    const cover = draft.media[0]?.path;
    const grades = collection.project.outputs.filter((o) => o.path === cover);
    const film = grades.length === 1 && grades[0]!.grade.film;
    patch(suggestPost(channel, collection.name, draft.mood, draft.detail, film ? stocks.stock(film)?.name : undefined));
  };
  const reload = async (accepted?: PostConflict) => {
    setSaving(true);
    try {
      let changed: PostConflict | undefined;
      const next = await reloadPostDrafts(collection.id, drafts, {
        accepted, inspect: value => { changed = value; },
      }).catch(() => null);
      setConflict(changed);
      if (!next) {
        notify(t(changed ? 'post.conflict' : 'post.reloadFailed'));
        return;
      }
      setDrafts(next);
      setFocus('');
      setFailed(false);
      notify(t(accepted ? 'post.keepConfirmed' : 'post.reloaded'));
    } finally { setSaving(false); }
  };
  const save = async () => {
    setSaving(true);
    try {
      const ok = await savePostDrafts(collection.id, drafts, files, dirty ? setDrafts : undefined);
      setFailed(!ok && dirty);
      notify(t(ok ? 'post.saved' : dirty ? 'post.checkDraft' : 'post.fail'));
      if (ok) { setPlanned({}); onDirty(false); }
      else review.refresh();
    } finally { setSaving(false); }
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(postText(draft));
      notify(t('post.copied'));
    } catch { notify(t('post.manual')); }
  };
  return <fieldset className="post-desk" disabled={saving} data-testid="post-desk">
    <div className="project-line">
      <select value={channel} aria-label={t('post.channel')} data-testid="post-channel" onChange={(e) => {
        choose(e.target.value as Channel); notify(''); setFocus('');
      }}>
        {CHANNELS.map((value) => <option key={value} value={value}>{t(`post.${value}`)}</option>)}
      </select>
      {held && <button className="library-btn" data-testid="post-reload" onClick={() => reload()}>{t('post.reload')}</button>}
      <button className="library-btn" data-testid="post-save" disabled={!!conflict || !!pending || (!review.checked && !!receipts.length)} onClick={save}>{t('post.save')}</button>
      <button className="library-btn is-primary" disabled={!postText(draft)} data-testid="post-copy" onClick={copy}>{t('post.copy')}</button>
    </div>
    <div role="status">{conflict ? t('post.conflict') : pending ? t('post.reviewVersion', { channel: t(`post.${pending}`) })
      : notice || t(held ? 'post.checkDraft' : 'post.local')}</div>
    {!review.checked && !!review.files.length && <small>{t('project.checking')}</small>}
    {review.checked && review.files.filter(o => review.status(o.path) !== 'matched').map(o =>
      <small data-testid="post-unavailable" key={o.path} title={o.path}>
        {baseName(o.path)} · {t(status(o.path) === 'changed' ? 'project.changed' : 'project.unknown')}
      </small>)}
    <div className="project-board">
      <section className="post-column">
        <h3>{t('post.order')} · {held ? saved.media.length : draft.media.length}</h3>
        {held && <div data-testid="post-held-order">
          {saved.media.map((file, i) => <small key={file.path} title={file.path}>
            {i === 0 ? t('post.cover') : i + 1} · {baseName(file.path)}
            {(!active.includes(file) || !review.checked) && ' · ' + t('post.previousVersion')}
          </small>)}
        </div>}
        {!held && <p>{t(`post.layout.${channel}`)}</p>}
        {preview ? <>
          <ExportPreview key={preview.path + preview.exportedAt} invalidate={review.invalidate} projectId={collection.id} file={preview}
            accept={replacement?.path === preview.path ? () => {
              const media = saved.media.map(f => f === replacement
                ? { path: preview.path, exportedAt: preview.exportedAt } : f);
              setDrafts({ ...drafts, [channel]: { ...saved, media } });
              setPlanned({ ...planned, [channel]: media });
              setFocus('');
              notify(t('post.chosen'));
            } : undefined} />
          <div className="project-line">
            <select value={preview.path} aria-label={t('project.outputs')} data-testid="post-file"
              onChange={(e) => setFocus(e.target.value)}>
              {files.map((o) => <option key={o.path} value={o.path} title={o.path}>
                {baseName(o.path)} · {o.grade.name || t('photoVersions.original')} · {publicationLabel(o.publishedOn)}
              </option>)}
            </select>
            <button className="library-btn" data-testid="post-add" disabled={held || selected.has(preview.path)} onClick={() => {
              patch({ media: [...saved.media, { path: preview.path, exportedAt: preview.exportedAt }] });
              setFocus(files.find((o) => o.path !== preview.path && !selected.has(o.path))?.path ?? preview.path);
            }}>{t('post.add')}</button>
          </div>
          <div className="project-line">
            <strong data-testid="post-publication">{publicationLabel(preview.publishedOn)}</strong>
            <button className="library-btn" data-testid="post-mark" disabled={held} onClick={() => record([preview], !marked)}>
              {t(marked ? 'post.undo' : 'post.mark', { channel: platformName })}
            </button>
          </div>
          <small>{t('post.reminder')}</small>
          {!held && draft.media.length > 1 && <button className="library-btn" data-testid="post-mark-all"
            disabled={draft.media.every((file) => byPath.get(file.path)?.publishedOn?.includes(channel))}
            onClick={() => record(draft.media, true)}>
            {t('post.batch', { count: draft.media.length, channel: platformName })}
          </button>}
          {held ? null : draft.media.length ? <LayoutPreview invalidate={review.invalidate} projectId={collection.id} media={layout} channel={channel} onSelect={setFocus} />
            : <small>{t('post.pick')}</small>}
          {!held && draft.media.map((file, i) => <div key={file.path} className="post-item" data-testid="post-item">
            <button className="project-row" title={file.path} aria-pressed={preview.path === file.path}
              onClick={() => setFocus(file.path)}>{i === 0 ? t('post.cover') : i + 1} · {baseName(file.path)}
              <small>{publicationLabel(byPath.get(file.path)?.publishedOn)}</small>
            </button>
            <button className="library-btn" aria-label={t('post.forward')} disabled={!i}
              onClick={() => move(i, i - 1)}>↑</button>
            <button className="library-btn" aria-label={t('post.later')} disabled={i === draft.media.length - 1}
              onClick={() => move(i, i + 1)}>↓</button>
            <button className="library-btn" aria-label={t('post.drop')}
              onClick={() => patch({ media: saved.media.filter(f => f !== file) })}>×</button>
          </div>)}
        </> : <p>{t('post.noPhotos')}</p>}
      </section>
      <section className="post-column">
        {conflict && <div className="post-conflict" data-testid="post-conflict">
          {conflict.channels.map(ch => {
            const remote = conflict.saved[ch];
            return <div key={ch}>
              <strong>{t('post.savedElsewhere', { channel: t(`post.${ch}`) })}</strong>
              {remote ? <>
                {(['title', 'body', 'tags', 'activity', 'detail', 'music', 'mood'] as const).map(field =>
                  remote[field] && <p key={field}>
                    <strong>{t(field === 'music' ? 'post.soundtrack' : `post.${field}`)}</strong>{'\n'}
                    {field === 'mood' ? t(`post.${remote.mood}`) : remote[field]}
                  </p>)}
                <ol>{remote.media.map((f, i) => <li key={f.path} title={f.path}>
                  {i === 0 && t('post.cover') + ' · '}{baseName(f.path)}
                </li>)}</ol>
              </> : <p>{t('post.noDraft')}</p>}
            </div>;
          })}
          <button className="library-btn" data-testid="post-keep" onClick={() => reload(conflict)}>
            {t('post.keepLocal')}
          </button>
        </div>}
        <label>{t('post.detail')}<input value={draft.detail} data-testid="post-detail"
          placeholder={t('post.example')} onChange={(e) => patch({ detail: e.target.value })} /></label>
        <div className="project-line">
          <select aria-label={t('post.mood')} data-testid="post-mood" value={draft.mood} onChange={(e) => patch({ mood: e.target.value as Mood })}>
            {MOODS.map((value) => <option key={value} value={value}>{t(`post.${value}`)}</option>)}
          </select>
          <button className="library-btn" disabled={held} data-testid="post-generate" onClick={generate}>{t('post.generate')}</button>
        </div>
        {(channel === 'douyin' || draft.music !== undefined) && <label>{t('post.soundtrack')}
          <textarea rows={2} data-testid="post-music-notes" value={draft.music ?? ''}
            onChange={(e) => patch({ music: e.target.value })} />
          <small data-testid="post-music">{t(`post.music.${draft.mood}`)}</small>
        </label>}
        <label>{t('post.title')}<input data-testid="post-title" value={draft.title} onChange={(e) => patch({ title: e.target.value })} /></label>
        <label>{t('post.body')}<textarea data-testid="post-body" rows={6} value={draft.body} onChange={(e) => patch({ body: e.target.value })} /></label>
        <label>{t('post.tags')}<input value={draft.tags} onChange={(e) => patch({ tags: e.target.value })} /></label>
        {(channel === 'rednote' || channel === 'douyin') && <>
          <label>{t('post.activity')}<input value={draft.activity} onChange={(e) => patch({ activity: e.target.value })} /></label>
          <small>{t('post.activityTip')}</small>
        </>}
      </section>
    </div>
  </fieldset>;
}
