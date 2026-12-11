// LibraryView.tsx — the persistent catalog browser (the library grid).
//
// The originals stay where the user keeps them; this window only reads the
// catalog and the preview thumbnails. Double-clicking a photograph opens it in
// the editor exactly like File › Open, with the visible page in the filmstrip.

import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import * as Menu from '@radix-ui/react-dropdown-menu';
import * as Dialog from '@radix-ui/react-dialog';
import type { ImportFormat } from '@shared/fileTypes';
import type { MouseEvent as ReactMouseEvent } from 'react';
import { tz } from '../i18n';
import { importFolderDialog, openFilesDialog } from './actions';
import { Import } from '../controls/icons';
import { HelpTip } from '../controls/HelpTip';
import { baseName, platform } from '../platform';
import { importPreviews, useSession } from '../state/session';
import { PreviewBuildStatus } from './PreviewBuildStatus';
import { LibraryReviewPreview } from './LibraryReviewPreview';
import { LibraryCompareDialog, type LibraryReviewMode } from './LibraryCompareDialog';
import { LibraryFolderTree } from './LibraryFolderTree';
import { settingsStore, useSettings } from '../state/settings';
import {
  addSelectionToCollection,
  clearError,
  clearSelection,
  createCollectionFromSelection,
  createSmartCollectionFromFilters,
  deleteCollectionById,
  deleteSmartCollectionById,
  exportCatalogXmp,
  importCatalogXmp,
  cancelImport,
  importPaths,
  openSelection,
  refreshEditedBadges,
  refreshCatalogBrowse,
  removeFromCatalog,
  removeSelectionFromCollection,
  renameEntryFile,
  renameCollectionById,
  renameSmartCollectionById,
  selectAll,
  selectOnly,
  selectRange,
  setColorLabel,
  setEntryMetadata,
  setFlag,
  setFilters,
  setLibraryOpen,
  setLibraryReference,
  libraryStore,
  loadVisibleThumbnails,
  setImportOpen,
  setRating,
  setSort,
  showAllPhotographs,
  showCollection,
  showFolder,
  showSmartCollection,
  syncDevelopSettings,
  toggleSelection,
  useLibrary,
  visibleEntries,
} from '../state/library';
import {
  folderTree,
  keywordGroups,
  type CatalogEntry,
  type ColorLabel,
  type Flag,
  type LibraryFilters,
  type Rating,
} from '@shared/catalog';
import './library.css';
import {
  computeGridColumns,
  computeVirtualGridWindow,
  estimateRowHeight,
  scrollTopForIndex,
} from './virtualGrid';

const RATING_OPTIONS: Rating[] = [0, 1, 2, 3, 4, 5];
const LABELS: { value: ColorLabel; en: string; zh: string }[] = [
  { value: 'none', en: 'None', zh: '无' },
  { value: 'red', en: 'Red', zh: '红' },
  { value: 'yellow', en: 'Yellow', zh: '黄' },
  { value: 'green', en: 'Green', zh: '绿' },
  { value: 'blue', en: 'Blue', zh: '蓝' },
  { value: 'purple', en: 'Purple', zh: '紫' },
];

/** Five clickable stars; clicking the current value clears the rating. */
function RatingButtons({ value, onChange, label }: { value: number | null; onChange: (next: Rating) => void; label: string }) {
  return (
    <span className="mark-stars" role="group" aria-label={label}>
      {([1, 2, 3, 4, 5] as const).map((n) => (
        <button key={n} type="button" className={`mark-star${value !== null && n <= value ? ' is-on' : ''}`}
          aria-label={tz(`${n} star`, `${n} 星`)} aria-pressed={value !== null && n <= value}
          onClick={() => onChange((value === n ? 0 : n) as Rating)}>★</button>
      ))}
    </span>
  );
}

const FLAGS: { value: Flag; en: string; zh: string }[] = [
  { value: 'pick', en: 'Pick', zh: '留用' },
  { value: 'reject', en: 'Reject', zh: '排除' },
  { value: 'none', en: 'None', zh: '无' },
];
function FlagButtons({ value, onChange }: { value: Flag | null; onChange: (next: Flag) => void }) {
  return (
    <span className="mark-flags">
      {FLAGS.map((o) => (
        <button key={o.value} type="button" className={`mark-flag is-${o.value}${value === o.value ? ' is-on' : ''}`}
          aria-pressed={value === o.value} title={tz(o.en, o.zh)}
          onClick={() => onChange(o.value)}>{tz(o.en, o.zh)}</button>
      ))}
    </span>
  );
}

function LabelSwatches({ value, onChange }: { value: ColorLabel | null; onChange: (next: ColorLabel) => void }) {
  return (
    <span className="mark-labels">
      {LABELS.map((l) => (
        <button key={l.value} type="button"
          className={`mark-swatch${value === l.value ? ' is-on' : ''}${l.value === 'none' ? ' is-none' : ''}`}
          style={l.value === 'none' ? undefined : { ['--swatch' as string]: labelColor(l.value) }}
          aria-label={tz(l.en, l.zh)} aria-pressed={value === l.value} title={tz(l.en, l.zh)}
          onClick={() => onChange(l.value)} />
      ))}
    </span>
  );
}

const PhotoMarksMenu = memo(function PhotoMarksMenu({ entry }: { entry: CatalogEntry }) {
  useSettings((s) => s.language);
  const label = tz(`Mark ${entry.name}`, `标记 ${entry.name}`);
  return <div className="library-mark-menu" onClick={(e) => e.stopPropagation()} onDoubleClick={(e) => e.stopPropagation()}
    onKeyDown={(e) => e.stopPropagation()}>
    <Menu.Root>
      <Menu.Trigger asChild><button type="button" className="library-more" aria-label={label} title={label}>⋯</button></Menu.Trigger>
      <Menu.Portal><Menu.Content className="menu library-marks-popup" align="end" sideOffset={4} collisionPadding={8}
        onEscapeKeyDown={(event) => event.stopPropagation()}>
        <Menu.Label className="menu-label">{tz('Flag', '旗标')}</Menu.Label>
        <Menu.RadioGroup value={entry.flag} onValueChange={(value) => void setFlag(value as Flag, [entry.path])}>
          {FLAGS.map((flag) => <Menu.RadioItem className="menu-item" key={flag.value} value={flag.value}>
            <Menu.ItemIndicator>✓ </Menu.ItemIndicator>{tz(flag.en, flag.zh)}
          </Menu.RadioItem>)}
        </Menu.RadioGroup>
        <Menu.Separator className="menu-sep" />
        <Menu.Label className="menu-label">{tz('Colour label', '色标')}</Menu.Label>
        <Menu.RadioGroup value={entry.label} onValueChange={(value) => void setColorLabel(value as ColorLabel, [entry.path])}>
          {LABELS.map((item) => <Menu.RadioItem className="menu-item" key={item.value} value={item.value}>
            <Menu.ItemIndicator>✓ </Menu.ItemIndicator>
            <span className="library-menu-swatch" style={{ backgroundColor: labelColor(item.value) }} />
            {tz(item.en, item.zh)}
          </Menu.RadioItem>)}
        </Menu.RadioGroup>
      </Menu.Content></Menu.Portal>
    </Menu.Root>
  </div>;
});

function labelColor(value: ColorLabel | 'all'): string {
  switch (value) {
    case 'red': return '#d9534f';
    case 'yellow': return '#e0b13a';
    case 'green': return '#5aa469';
    case 'blue': return '#5b8dd9';
    case 'purple': return '#9a72c8';
    default: return 'transparent';
  }
}

function formatBytes(size: number): string {
  if (!Number.isFinite(size) || size <= 0) return '—';
  if (size >= 1024 * 1024 * 1024) return `${(size / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  if (size >= 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(size / 1024))} KB`;
}

function formatDate(ms: number): string {
  if (!ms) return '—';
  try {
    return new Date(ms).toLocaleString();
  } catch {
    return '—';
  }
}

/** The metadata side panel: file facts plus catalogue metadata for the selection. */
function MetadataPanel({ entries, selection }: { entries: CatalogEntry[]; selection: string[] }) {
  const stocks = useSession((s) => s.catalog);
  const selected = useMemo(() => {
    const wanted = new Set(selection);
    return entries.filter((e) => wanted.has(e.path));
  }, [entries, selection]);
  const single = selected.length === 1 ? selected[0]! : null;
  const [title, setTitle] = useState('');
  const [caption, setCaption] = useState('');
  const [keyword, setKeyword] = useState('');
  const [renaming, setRenaming] = useState(false);
  const [renameName, setRenameName] = useState('');

  useEffect(() => {
    setTitle(single?.title ?? '');
    setCaption(single?.caption ?? '');
    setKeyword('');
  }, [single?.path, single?.title, single?.caption]);

  const saveTitle = () => {
    if (single && title !== single.title) void setEntryMetadata(single.path, { title });
  };
  const saveCaption = () => {
    if (single && caption !== single.caption) void setEntryMetadata(single.path, { caption });
  };
  const addKeyword = () => {
    const word = keyword.trim();
    if (!single || !word || single.keywords.includes(word)) {
      setKeyword('');
      return;
    }
    void setEntryMetadata(single.path, { keywords: [...single.keywords, word] });
    setKeyword('');
  };

  if (selected.length === 0) {
    return (
      <aside className="library-meta" data-testid="library-meta">
        <div className="library-meta-empty">{tz('Select a photograph to see its metadata.', '选择一张照片查看元数据。')}</div>
      </aside>
    );
  }

  if (!single) {
    const first = selected[0]!;
    const sharedRating = selected.every((e) => e.rating === first.rating) ? first.rating : null;
    const sharedFlag = selected.every((e) => e.flag === first.flag) ? first.flag : null;
    const sharedLabel = selected.every((e) => e.label === first.label) ? first.label : null;
    return (
      <aside className="library-meta" data-testid="library-meta">
        <div className="library-meta-title">{selected.length} {tz('photographs selected', '张照片已选')}</div>
        <div className="library-meta-row" data-testid="library-meta-rating">
          <span>{tz('Rating', '星级')}</span>
          <RatingButtons value={sharedRating} onChange={(r) => void setRating(r)} label={tz('Rating', '星级')} />
        </div>
        <div className="library-meta-row" data-testid="library-meta-flag">
          <span>{tz('Flag', '旗标')}</span>
          <FlagButtons value={sharedFlag} onChange={(f) => void setFlag(f)} />
        </div>
        <div className="library-meta-row" data-testid="library-meta-label">
          <span>{tz('Label', '颜色')}</span>
          <LabelSwatches value={sharedLabel} onChange={(l) => void setColorLabel(l)} />
        </div>
        <div className="inline-action-tip">
          <button className="library-btn library-meta-wide" onClick={() => void syncDevelopSettings()} data-testid="library-sync">
            {tz('Sync Settings', '同步修改设置')}
          </button>
          <HelpTip text={tz('Copies develop settings from the last-selected photograph and keeps each target’s crop, masks and object removal.', '同步最后选中照片的显影设置，保留每张目标照片的裁剪、蒙版和消除。')} />
        </div>
      </aside>
    );
  }

  return (
    <aside className="library-meta" data-testid="library-meta">
      <div className="library-meta-title" title={single.path}>{single.name || baseName(single.path)}</div>
      <div className="library-meta-sub">{single.folder}</div>
      <div className="library-meta-facts">
        <div><span>{tz('Size', '大小')}</span><b>{formatBytes(single.size)}</b></div>
        <div><span>{tz('Modified', '修改时间')}</span><b>{formatDate(single.mtimeMs)}</b></div>
        <div><span>{tz('Imported', '导入时间')}</span><b>{formatDate(single.importedAt)}</b></div>
        {single.shooting?.camera && <div><span>{tz('Camera', '相机')}</span><b>{single.shooting.camera}</b></div>}
        {single.shooting?.lens && <div><span>{tz('Lens', '镜头')}</span><b>{single.shooting.lens}</b></div>}
        {single.shooting?.focalMm && <div><span>{tz('Focal length', '焦距')}</span><b>{Number(single.shooting.focalMm.toPrecision(4))} mm</b></div>}
        {single.shooting?.aperture && <div><span>{tz('Aperture', '光圈')}</span><b>f/{Number(single.shooting.aperture.toPrecision(3))}</b></div>}
        {single.shooting?.shutterSeconds && <div><span>{tz('Shutter', '快门')}</span><b>{
          single.shooting.shutterSeconds < 0.25
            ? `1/${Math.round(1 / single.shooting.shutterSeconds)} s`
            : `${Number(single.shooting.shutterSeconds.toPrecision(3))} s`
        }</b></div>}
        {single.shooting?.iso && <div><span>ISO</span><b>{single.shooting.iso}</b></div>}
        {single.shooting?.fileFormat && <div><span>{tz('Format', '格式')}</span><b>{single.shooting.fileFormat}</b></div>}
        {single.filmStock && <div><span>{tz('Film stock', '胶卷')}</span><b>{stocks.stock(single.filmStock)?.name ?? single.filmStock}</b></div>}
      </div>
      <div className="inline-action-tip">
        <button className="library-btn library-meta-wide" data-testid="library-rename" onClick={() => { setRenameName(single.name); setRenaming(true); }}>
          {tz('Rename on disk…', '重命名文件…')}
        </button>
        <HelpTip text={tz('Renames the original file in place; sidecar edits and the preview follow it.', '就地重命名原文件；修改记录与预览会随文件迁移。')} />
      </div>
      <div className="library-xmp-actions">
        <button type="button" className="library-btn" data-testid="library-xmp-import"
          onClick={() => void importCatalogXmp(single.path)}>{tz('Import XMP…', '导入 XMP…')}</button>
        <button type="button" className="library-btn" data-testid="library-xmp-export"
          onClick={() => void exportCatalogXmp(single.path)}>{tz('Export XMP…', '导出 XMP…')}</button>
      </div>
      <label className="library-meta-field">
        {tz('Title', '标题')}
        <input value={title} onChange={(e) => setTitle(e.target.value)} onBlur={saveTitle} onKeyDown={(e) => { if (e.key === 'Enter') saveTitle(); }} data-testid="library-meta-title" />
      </label>
      <label className="library-meta-field">
        {tz('Caption', '说明')}
        <textarea value={caption} onChange={(e) => setCaption(e.target.value)} onBlur={saveCaption} rows={3} data-testid="library-meta-caption" />
      </label>
      <div className="library-meta-field">
        {tz('Keywords', '关键字')}
        <div className="library-keywords">
          {single.keywords.length === 0 && <span className="library-meta-hint">{tz('None', '无')}</span>}
          {single.keywords.map((word) => (
            <button
              key={word}
              className="library-keyword"
              title={tz('Remove keyword', '移除关键字')}
              onClick={() => void setEntryMetadata(single.path, { keywords: single.keywords.filter((k) => k !== word) })}
            >
              {word} ✕
            </button>
          ))}
        </div>
        <div className="library-keyword-add">
          <input
            value={keyword}
            placeholder={tz('Add keyword…', '添加关键字…')}
            onChange={(e) => setKeyword(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') addKeyword(); }}
            data-testid="library-meta-keyword"
          />
          <button className="library-btn" onClick={addKeyword}>＋</button>
        </div>
      </div>
      <div className="library-meta-marks">
        <div className="library-meta-row" data-testid="library-meta-rating">
          <span>{tz('Rating', '星级')}</span>
          <RatingButtons value={single.rating} onChange={(r) => void setRating(r, [single.path])} label={tz('Rating', '星级')} />
        </div>
        <div className="library-meta-row" data-testid="library-meta-flag">
          <span>{tz('Flag', '旗标')}</span>
          <FlagButtons value={single.flag} onChange={(f) => void setFlag(f, [single.path])} />
        </div>
        <div className="library-meta-row" data-testid="library-meta-label">
          <span>{tz('Label', '颜色')}</span>
          <LabelSwatches value={single.label} onChange={(l) => void setColorLabel(l, [single.path])} />
        </div>
      </div>
      <button className="library-btn library-meta-wide" disabled={selection.length < 2} onClick={() => void syncDevelopSettings()} data-testid="library-sync">
        {tz('Sync Settings', '同步修改设置')}
      </button>
      {renaming && (
        <div className="library-modal-backdrop" data-testid="library-rename-dialog" onClick={() => setRenaming(false)}>
          <div className="library-modal" onClick={(e) => e.stopPropagation()}>
            <div className="library-modal-title">{tz('Rename photograph', '重命名照片')}</div>
            <div className="library-modal-body">
              <input
                className="library-rename-input"
                value={renameName}
                autoFocus
                onChange={(e) => setRenameName(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') { void renameEntryFile(single.path, renameName); setRenaming(false); } }}
                data-testid="library-rename-input"
              />
              <div className="library-meta-hint">{tz('The extension is kept when you leave it out.', '不写扩展名时沿用原扩展名。')}</div>
            </div>
            <div className="library-modal-actions">
              <button className="library-btn" onClick={() => setRenaming(false)}>{tz('Cancel', '取消')}</button>
              <button className="library-btn is-primary" data-testid="library-rename-confirm" onClick={() => { void renameEntryFile(single.path, renameName); setRenaming(false); }}>
                {tz('Rename', '重命名')}
              </button>
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}

/** Import modal: choose folder or files, then show preview-generation progress. */
function ImportDialog({ onClose }: { onClose: () => void }) {
  const busy = useLibrary((s) => s.busy);
  const progress = useLibrary((s) => s.progress);
  const failures = useLibrary((s) => s.failures);
  const error = useLibrary((s) => s.error);
  const [format, setFormat] = useState<ImportFormat>('all');
  const [kind, setKind] = useState<'folder' | 'files'>('folder');

  const [picking, setPicking] = useState(false);
  const locked = picking || !!busy;
  const start = async () => {
    if (locked) return;
    setPicking(true);
    try {
      const title = kind === 'folder' ? tz('Import Folder…', '导入文件夹…') : tz('Import Photos…', '导入照片…');
      const folder = kind === 'folder' ? await platform().pickFolder(title) : null;
      const paths = kind === 'files' ? await platform().pickFiles(title, format) : folder ? [folder] : [];
      if (paths.length === 0) return;
      await importPaths(paths, format);
      const result = libraryStore.getState();
      if (!result.error && !result.failures.length) onClose();
    } catch (e) {
      libraryStore.setState({ error: tz(`Could not choose photos: ${String(e)}`, `无法选择照片：${String(e)}`) });
    } finally {
      setPicking(false);
    }
  };

  return (
    <div className="library-modal-backdrop" data-testid="library-import-dialog" onClick={onClose}>
      <div className="library-modal" role="dialog" aria-modal="true" aria-label={tz('Import photographs', '导入照片')}
        onClick={(e) => e.stopPropagation()} onKeyDown={(e) => { e.stopPropagation(); if (e.key === 'Escape') onClose(); }}>
        <div className="library-modal-title">{tz('Import photographs', '导入照片')}</div>
        <div className="library-modal-body">
          <label className="library-radio">
            <input type="radio" disabled={locked} checked={kind === 'folder'} onChange={() => setKind('folder')} />
            {tz('Folder (includes sub-folders)', '文件夹（含子文件夹）')}
          </label>
          <label className="library-radio">
            <input type="radio" disabled={locked} checked={kind === 'files'} onChange={() => setKind('files')} />
            {tz('Individual photographs', '单张照片')}
          </label>
          <label className="library-import-format">
            {tz('File type', '文件类型')}
            <select value={format} disabled={locked} onChange={(e) => setFormat(e.target.value as ImportFormat)} data-testid="library-import-format">
              <option value="all">{tz('All supported photos', '全部支持的照片')}</option>
              <option value="raw">{tz('RAW only', '仅 RAW')}</option>
              <option value="jpeg">{tz('JPEG only (.jpg, .jpeg)', '仅 JPEG（.jpg、.jpeg）')}</option>
            </select>
          </label>
          {error && <div role="alert">{error}</div>}
          <div className="library-meta-hint">
            {tz('Photos are referenced in place; originals are never copied or modified.', '照片按原位置引用，不会复制或修改原图。')}
          </div>
          {busy && (
            <div className="library-progress" data-testid="library-import-progress">
              <span>{busy}{progress ? ` ${Math.round((progress.done / Math.max(1, progress.total)) * 100)}%` : ''}</span>
              <button className="library-btn" onClick={() => cancelImport()} data-testid="library-import-stop">
                {tz('Stop', '停止')}
              </button>
            </div>
          )}
          {!busy && failures.length > 0 && (
            <div className="library-import-failures" data-testid="library-import-failures">
              <span>
                {tz(
                  `${failures.length} file(s) had no readable preview.`,
                  `${failures.length} 个文件没有可读的预览。`,
                )}
              </span>
              <button className="library-btn" onClick={() => void importPaths(failures)} data-testid="library-import-retry">
                {tz('Retry', '重试')}
              </button>
            </div>
          )}
        </div>
        <div className="library-modal-actions">
          <button className="library-btn" onClick={onClose}>{tz('Cancel', '取消')}</button>
          <button className="library-btn is-primary" disabled={locked} onClick={() => void start()} data-testid="library-import-start">
            {tz('Choose…', '选择…')}
          </button>
        </div>
      </div>
    </div>
  );
}

export function LibraryView() {
  const catalog = useLibrary((s) => s.catalog);
  const thumbs = useLibrary((s) => s.thumbs);
  const filters = useLibrary((s) => s.filters);
  const sort = useLibrary((s) => s.sort);
  const persistedCatalog = useLibrary((s) => s.persistedCatalog);
  const entries = useLibrary(visibleEntries);
  const stocks = useSession((s) => s.catalog);
  const { lenses, isoValues, filmStocks } = useMemo(() => {
    const lensSet = new Set<string>();
    const isoSet = new Set<number>();
    const films = new Set<string>();
    for (const { shooting, filmStock } of catalog.entries) {
      if (shooting?.lens) lensSet.add(shooting.lens);
      if (shooting?.iso) isoSet.add(shooting.iso);
      if (filmStock) films.add(filmStock);
    }
    return {
      lenses: [...lensSet].sort((a, b) => a.localeCompare(b)),
      isoValues: [...isoSet].sort((a, b) => a - b),
      filmStocks: [...films].map((id) => ({ id, name: stocks.stock(id)?.name ?? id })).sort((a, b) => a.name.localeCompare(b.name)),
    };
  }, [catalog.entries, stocks]);
  const selection = useLibrary((s) => s.selection);
  const referencePath = useLibrary((s) => s.referencePath);
  const busy = useLibrary((s) => s.busy);
  const progress = useLibrary((s) => s.progress);
  const error = useLibrary((s) => s.error);
  const editorHasPhoto = useSession((s) => !!s.selection);
  const thumbSize = useSettings((s) => s.libraryThumbSize);
  const gridRef = useRef<HTMLDivElement>(null);
  const importOpen = useLibrary((s) => s.importOpen);
  const [collectionDraft, setCollectionDraft] = useState<string | null>(null);
  const [smartDraft, setSmartDraft] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState<{ kind: 'collection' | 'smart'; id: string; name: string } | null>(null);
  const [loupeOpen, setLoupeOpen] = useState(false);
  const loupeIndex = loupeOpen ? entries.findIndex((entry) => entry.path === selection.at(-1)) : -1;
  const loupeEntry = entries[loupeIndex];
  const loupeButton = useRef<HTMLButtonElement>(null);
  const reviewButton = useRef<HTMLButtonElement>(null);
  const [reviewMode, setReviewMode] = useState<LibraryReviewMode | null>(null);

  // Virtual grid layout metrics: only visible rows + overscan stay mounted in the DOM.
  const [gridMetrics, setGridMetrics] = useState({
    width: 1024,
    height: 768,
    paddingX: 28,
    paddingTop: 14,
    gap: 12,
    uiScale: 1,
  });
  const [measuredRowHeight, setMeasuredRowHeight] = useState<number | null>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const scrollRafRef = useRef<number | null>(null);

  useLayoutEffect(() => {
    const el = gridRef.current;
    if (!el) return;
    const measure = () => {
      const cs = getComputedStyle(el);
      const padL = parseFloat(cs.paddingLeft) || 14;
      const padR = parseFloat(cs.paddingRight) || 14;
      const padT = parseFloat(cs.paddingTop) || 14;
      const gap = parseFloat(cs.rowGap || cs.gap) || 12;
      const uiScale = parseFloat(cs.getPropertyValue('--ui-scale')) || 1;
      setGridMetrics({
        width: el.clientWidth || 1024,
        height: el.clientHeight || 768,
        paddingX: padL + padR,
        paddingTop: padT,
        gap,
        uiScale,
      });
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const innerWidth = Math.max(120, gridMetrics.width - gridMetrics.paddingX);
  const minCardWidth = thumbSize * gridMetrics.uiScale;
  const columns = computeGridColumns(innerWidth, minCardWidth, gridMetrics.gap);
  const rowHeight = measuredRowHeight ?? estimateRowHeight(innerWidth, columns, gridMetrics.gap, gridMetrics.uiScale);
  const virtualWindow = useMemo(
    () => computeVirtualGridWindow({
      totalCount: entries.length,
      columns,
      rowHeight,
      gap: gridMetrics.gap,
      scrollTop,
      viewportHeight: gridMetrics.height,
      overscanRows: 3,
    }),
    [entries.length, columns, rowHeight, gridMetrics.gap, scrollTop, gridMetrics.height],
  );
  const visibleSlice = useMemo(
    () => entries.slice(virtualWindow.startIndex, virtualWindow.endIndex),
    [entries, virtualWindow.startIndex, virtualWindow.endIndex],
  );
  useEffect(() => {
    loadVisibleThumbnails(visibleSlice);
    return () => loadVisibleThumbnails([]);
  }, [visibleSlice]);

  useLayoutEffect(() => {
    const el = gridRef.current;
    if (!el || visibleSlice.length === 0) return;
    const cell = el.querySelector<HTMLElement>('.library-cell');
    if (!cell) return;
    const h = Math.round(cell.getBoundingClientRect().height);
    if (h > 0 && Math.abs(h - (measuredRowHeight ?? 0)) > 1) setMeasuredRowHeight(h);
  }, [visibleSlice.length, columns, thumbSize, innerWidth, measuredRowHeight]);

  useEffect(() => {
    if (gridRef.current) gridRef.current.scrollTop = 0;
    setScrollTop(0);
  }, [filters, sort]);

  useEffect(() => () => {
    if (scrollRafRef.current !== null) cancelAnimationFrame(scrollRafRef.current);
  }, []);

  const onGridScroll = () => {
    const el = gridRef.current;
    if (!el || scrollRafRef.current !== null) return;
    scrollRafRef.current = requestAnimationFrame(() => {
      scrollRafRef.current = null;
      if (gridRef.current) setScrollTop(gridRef.current.scrollTop);
    });
  };
  const selected = useMemo(() => new Set(selection), [selection]);
  const folders = useMemo(() => folderTree(catalog.entries), [catalog.entries]);
  const keywords = useMemo(() => keywordGroups(catalog.entries), [catalog.entries]);
  const collections = useMemo(
    () => {
      const paths = new Set(catalog.entries.map((entry) => entry.path.toLowerCase()));
      return catalog.collections.map((c) => ({ ...c, count: c.paths.filter((path) => paths.has(path)).length }));
    },
    [catalog.collections, catalog.entries],
  );
  const smartCollections = catalog.smartCollections;
  const currentFolder = filters.folder;
  const currentCollection = filters.collectionId;
  const currentSmart = filters.smartId;
  const inCollection = currentCollection ? catalog.collections.find((c) => c.id === currentCollection) : null;

  useEffect(() => {
    void refreshEditedBadges();
  }, []);

  useEffect(() => {
    void refreshCatalogBrowse();
  }, [catalog, filters, persistedCatalog]);

  const moveSelection = useCallback((delta: number, skip?: string) => {
    const list = visibleEntries();
    const index = list.findIndex((entry) => entry.path === selection.at(-1));
    let next = Math.max(0, Math.min(list.length - 1, index < 0 ? 0 : index + delta));
    if (skip && list[next]?.path === skip) next += Math.sign(delta);
    const entry = list[next];
    if (!entry) return;
    selectOnly(entry.path);
    const el = gridRef.current;
    if (!el) return;
    const targetTop = scrollTopForIndex(next, columns, rowHeight, gridMetrics.gap, gridMetrics.paddingTop, el.scrollTop, gridMetrics.height);
    if (targetTop !== null) {
      el.scrollTop = targetTop;
      setScrollTop(targetTop);
    }
  }, [selection, columns, rowHeight, gridMetrics]);

  const openLoupe = useCallback(() => {
    const list = visibleEntries();
    if (!list[0]) return;
    if (!list.some((entry) => entry.path === selection.at(-1))) moveSelection(0);
    setLoupeOpen(true);
  }, [selection, moveSelection]);

  const openReview = useCallback((mode: LibraryReviewMode) => {
    const list = visibleEntries();
    if (mode === 'reference') {
      if (!referencePath || !catalog.entries.some((entry) => entry.path === referencePath)) return;
      const candidate = list.find((entry) => entry.path === selection.at(-1) && entry.path !== referencePath)
        ?? list.find((entry) => entry.path !== referencePath);
      if (!candidate) return;
      selectOnly(candidate.path);
    } else {
      const selectedPaths = new Set(selection);
      if (list.filter((entry) => selectedPaths.has(entry.path)).length < 2) return;
    }
    setReviewMode(mode);
  }, [catalog.entries, selection, referencePath]);

  // Keyboard: arrows move the selection, 1–5 rate, P/X/U flag, Delete removes
  // from the catalog, Enter opens, Esc returns to the editor.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || importOpen || document.querySelector('.library-marks-popup, .library-modal-backdrop')) return;
      const target = event.target as HTMLElement | null;
      if (target && (['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.isContentEditable)) return;
      const key = event.key.toLowerCase();
      const plain = !event.ctrlKey && !event.metaKey && !event.altKey;
      if (reviewMode) {
        if (plain && !event.repeat && (reviewMode === 'compare' && key === 'c' || reviewMode === 'survey' && key === 'n')) {
          event.preventDefault();
          setReviewMode(null);
        }
        return;
      }
      if (plain && !loupeOpen && (key === 'c' || key === 'n')) {
        if (!event.repeat) openReview(key === 'c' ? 'compare' : 'survey');
        event.preventDefault();
        return;
      }
      if (!event.ctrlKey && !event.metaKey && !event.altKey && event.key.toLowerCase() === 'e') {
        if (!event.repeat) {
          if (loupeOpen) setLoupeOpen(false);
          else openLoupe();
        }
        event.preventDefault();
        return;
      }
      if (event.key === 'Escape') {
        if (loupeOpen) { setLoupeOpen(false); return; }
        clearSelection();
        if (editorHasPhoto) setLibraryOpen(false);
      } else if (event.key === 'ArrowRight') moveSelection(1);
      else if (event.key === 'ArrowLeft') moveSelection(-1);
      else if (event.key === 'ArrowDown') moveSelection(loupeOpen ? 1 : columns);
      else if (event.key === 'ArrowUp') moveSelection(loupeOpen ? -1 : -columns);
      else if (event.key === 'Enter' && target?.tagName !== 'BUTTON') void openSelection(undefined, selection.at(-1));
      else if (/^[0-5]$/.test(event.key)) void setRating(Number(event.key) as Rating);
      else if (event.key === 'p' || event.key === 'P') void setFlag('pick');
      else if (event.key === 'x' || event.key === 'X') void setFlag('reject');
      else if (event.key === 'u' || event.key === 'U') void setFlag('none');
      else if (event.key === 'Delete' || event.key === 'Backspace') void removeFromCatalog();
      else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'a') { event.preventDefault(); selectAll(); }
      else return;
      event.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selection, editorHasPhoto, importOpen, columns, loupeOpen, moveSelection, openLoupe, openReview, reviewMode]);

  const doubleClickSet = useRef<string[]>([]);
  const onCellClick = (event: ReactMouseEvent, path: string) => {
    if (event.detail === 1) doubleClickSet.current = selected.has(path) ? selection : [path];
    if (event.shiftKey) selectRange(path);
    else if (event.ctrlKey || event.metaKey) toggleSelection(path);
    else selectOnly(path);
  };

  const submitCollection = () => {
    const name = (collectionDraft ?? '').trim();
    setCollectionDraft(null);
    if (name) void createCollectionFromSelection(name);
  };

  const submitSmart = () => {
    const name = (smartDraft ?? '').trim();
    setSmartDraft(null);
    if (name) void createSmartCollectionFromFilters(name);
  };

  const commitRename = () => {
    const draft = renameDraft;
    setRenameDraft(null);
    const name = (draft?.name ?? '').trim();
    if (!draft || !name) return;
    if (draft.kind === 'collection') void renameCollectionById(draft.id, name);
    else void renameSmartCollectionById(draft.id, name);
  };

  const total = catalog.entries.length;
  const reference = referencePath ? catalog.entries.find((entry) => entry.path === referencePath) : undefined;
  const compareEntries = reviewMode === 'reference'
    ? [reference, entries.find((entry) => entry.path === selection.at(-1))].filter((entry) => entry !== undefined)
    : reviewMode ? entries.filter((entry) => selected.has(entry.path)) : [];
  return (
    <div className="library" data-testid="library">
      <div className="library-toolbar">
        <button className="library-btn" onClick={() => setImportOpen(true)} data-testid="library-import">
          <Import /> {tz('Import…', '导入…')}
        </button>
        <button ref={loupeButton} type="button" className="library-btn" disabled={!entries.length}
          title="E" onClick={openLoupe} data-testid="library-open-loupe">{tz('Loupe', '放大预览')}</button>
        <Menu.Root>
          <Menu.Trigger asChild>
            <button ref={reviewButton} type="button" className="library-btn" data-testid="library-review-menu">{tz('Review', '审片')}</button>
          </Menu.Trigger>
          <Menu.Portal>
            <Menu.Content className="menu library-marks-popup" align="start" sideOffset={4}>
              <Menu.Item className="menu-item" disabled={selection.length < 2} onSelect={() => openReview('compare')}>
                {tz('Compare', '并排对比')} <kbd>C</kbd>
              </Menu.Item>
              <Menu.Item className="menu-item" disabled={selection.length < 2} onSelect={() => openReview('survey')}>
                {tz('Survey', '筛选视图')} <kbd>N</kbd>
              </Menu.Item>
              <Menu.Separator className="menu-sep" />
              <Menu.Item className="menu-item" disabled={!selection.length} data-testid="library-review-pin"
                onSelect={() => setLibraryReference(selection.at(-1) ?? null)}>
                {tz('Set as reference', '设为参考图')}
              </Menu.Item>
              <Menu.Item className="menu-item" data-testid="library-reference-open"
                disabled={!reference || !entries.some((entry) => entry.path !== referencePath)}
                onSelect={() => openReview('reference')}>{tz('Reference view', '参考视图')}</Menu.Item>
              {reference && <Menu.Item className="menu-item" onSelect={() => setLibraryReference(null)}>{tz('Clear reference', '清除参考图')}</Menu.Item>}
            </Menu.Content>
          </Menu.Portal>
        </Menu.Root>
        <input
          className="library-search"
          placeholder={tz('Search name, folder, title or caption', '搜索文件名、文件夹、标题或说明')}
          value={filters.search}
          onChange={(e) => setFilters({ search: e.target.value })}
          data-testid="library-search"
        />
        <label className="library-filter">
          {tz('Stars', '星级')}
          <select value={filters.ratingMin} onChange={(e) => setFilters({ ratingMin: Number(e.target.value) as Rating })} data-testid="library-rating-filter">
            {RATING_OPTIONS.map((r) => <option key={r} value={r}>{r === 0 ? tz('Any', '不限') : `${r}★+`}</option>)}
          </select>
        </label>
        <label className="library-filter">
          {tz('Flag', '旗标')}
          <select value={filters.flag} onChange={(e) => setFilters({ flag: e.target.value as LibraryFilters['flag'] })} data-testid="library-flag-filter">
            <option value="all">{tz('All', '全部')}</option>
            <option value="pick">{tz('Picked', '留用')}</option>
            <option value="reject">{tz('Rejected', '排除')}</option>
            <option value="none">{tz('Unflagged', '未标')}</option>
          </select>
        </label>
        <label className="library-filter">
          {tz('Label', '颜色')}
          <select value={filters.label} onChange={(e) => setFilters({ label: e.target.value as LibraryFilters['label'] })} data-testid="library-label-filter">
            <option value="all">{tz('All', '全部')}</option>
            {LABELS.filter((l) => l.value !== 'none').map((l) => <option key={l.value} value={l.value}>{tz(l.en, l.zh)}</option>)}
            <option value="none">{tz('None', '无')}</option>
          </select>
        </label>
        <label className="library-filter">
          {tz('Lens', '镜头')}
          <select className="library-lens-filter" value={filters.lens ?? ''} onChange={(e) => setFilters({ lens: e.target.value || undefined })}
            disabled={!lenses.length && !filters.lens} data-testid="library-lens-filter">
            <option value="">{tz('Any', '不限')}</option>
            {filters.lens && !lenses.includes(filters.lens) && <option value={filters.lens}>{filters.lens}</option>}
            {lenses.map((lens) => <option key={lens} value={lens}>{lens}</option>)}
          </select>
        </label>
        <label className="library-filter">
          ISO
          <select value={filters.iso ?? ''} onChange={(e) => setFilters({ iso: e.target.value ? Number(e.target.value) : undefined })}
            disabled={!isoValues.length && filters.iso === undefined} data-testid="library-iso-filter">
            <option value="">{tz('Any', '不限')}</option>
            {filters.iso !== undefined && !isoValues.includes(filters.iso) && <option value={filters.iso}>{filters.iso}</option>}
            {isoValues.map((iso) => <option key={iso} value={iso}>{iso}</option>)}
          </select>
        </label>
        <label className="library-filter">
          {tz('Film stock', '胶卷')}
          <select className="library-lens-filter" value={filters.filmStock ?? ''} onChange={(e) => setFilters({ filmStock: e.target.value || undefined })}
            disabled={!filmStocks.length && !filters.filmStock} data-testid="library-film-stock-filter">
            <option value="">{tz('Any', '不限')}</option>
            {filters.filmStock && !filmStocks.some(({ id }) => id === filters.filmStock) && <option value={filters.filmStock}>{filters.filmStock}</option>}
            {filmStocks.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>
        <label className="library-filter">
          {tz('Size', '大小')}
          <input type="range" min={96} max={240} step={8} value={thumbSize} title={`${thumbSize}px`}
            onChange={(e) => settingsStore.getState().set('libraryThumbSize', Number(e.target.value))}
            data-testid="library-thumb-size" />
        </label>
        <label className="library-filter">
          {tz('Sort', '排序')}
          <select value={`${sort.key}:${sort.descending ? 'desc' : 'asc'}`} onChange={(e) => {
            const [key, dir] = e.target.value.split(':');
            setSort({ key: key as typeof sort.key, descending: dir === 'desc' });
          }} data-testid="library-sort">
            <option value="captured:desc">{tz('Captured ↓', '拍摄时间 ↓')}</option>
            <option value="captured:asc">{tz('Captured ↑', '拍摄时间 ↑')}</option>
            <option value="date:desc">{tz('Date ↓', '日期 ↓')}</option>
            <option value="date:asc">{tz('Date ↑', '日期 ↑')}</option>
            <option value="imported:desc">{tz('Imported ↓', '导入 ↓')}</option>
            <option value="name:asc">{tz('Name ↑', '名称 ↑')}</option>
            <option value="name:desc">{tz('Name ↓', '名称 ↓')}</option>
            <option value="rating:desc">{tz('Stars ↓', '星级 ↓')}</option>
            <option value="folder:asc">{tz('Folder ↑', '文件夹 ↑')}</option>
          </select>
        </label>
        <span className="library-count" data-testid="library-count">{entries.length} / {total}</span>
      </div>
      <PreviewBuildStatus queue={importPreviews} />
      <div className="library-body">
        <aside className="library-side">
          <button className={`library-side-row${!currentFolder && !currentCollection && !currentSmart ? ' is-active' : ''}`} onClick={showAllPhotographs} data-testid="library-all">
            {tz('All Photographs', '所有照片')} <span>{total}</span>
          </button>

          <div className="library-side-title">{tz('Folders', '文件夹')}</div>
          <LibraryFolderTree nodes={folders} current={currentFolder} onSelect={showFolder} />

          <div className="library-side-title">
            {tz('Collections', '集合')}
            <button className="library-side-add" title={tz('New collection from selection', '用所选照片新建集合')} onClick={() => setCollectionDraft('')} data-testid="library-new-collection">＋</button>
          </div>
          {collectionDraft !== null && (
            <div className="library-draft">
              <input
                autoFocus
                value={collectionDraft}
                placeholder={tz('Collection name', '集合名称')}
                onChange={(e) => setCollectionDraft(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') submitCollection(); if (e.key === 'Escape') setCollectionDraft(null); }}
                data-testid="library-collection-name"
              />
              <button className="library-btn" onClick={submitCollection}>OK</button>
            </div>
          )}
          {collections.map((collection) => (
            <div key={collection.id} className={`library-side-item${currentCollection === collection.id ? ' is-active' : ''}`}>
              {renameDraft?.kind === 'collection' && renameDraft.id === collection.id ? (
                <input
                  autoFocus
                  className="library-side-input"
                  value={renameDraft.name}
                  onChange={(e) => setRenameDraft({ ...renameDraft, name: e.target.value })}
                  onKeyDown={(e) => { if (e.key === 'Enter') commitRename(); if (e.key === 'Escape') setRenameDraft(null); }}
                  onBlur={() => setRenameDraft(null)}
                  data-testid="library-rename-input"
                />
              ) : (
                <button className="library-side-row" onClick={() => showCollection(collection.id)} data-testid="library-collection">
                  {collection.name} <span>{collection.count}</span>
                </button>
              )}
              <span className="library-side-tools">
                <button title={tz('Remove selection from collection', '从集合中移除所选')} onClick={() => void removeSelectionFromCollection(collection.id)}>−</button>
                <button title={tz('Rename', '重命名')} onClick={() => setRenameDraft({ kind: 'collection', id: collection.id, name: collection.name })} data-testid="library-rename-collection">✎</button>
                <button title={tz('Delete collection', '删除集合')} onClick={() => void deleteCollectionById(collection.id)}>✕</button>
              </span>
            </div>
          ))}

          <div className="library-side-title">
            {tz('Smart Collections', '智能集合')}
            <button className="library-side-add" title={tz('Save current filters as a smart collection', '把当前筛选保存为智能集合')} onClick={() => setSmartDraft('')} data-testid="library-new-smart">＋</button>
          </div>
          {smartDraft !== null && (
            <div className="library-draft">
              <input
                autoFocus
                value={smartDraft}
                placeholder={tz('Smart collection name', '智能集合名称')}
                onChange={(e) => setSmartDraft(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') submitSmart(); if (e.key === 'Escape') setSmartDraft(null); }}
                data-testid="library-smart-name"
              />
              <button className="library-btn" onClick={submitSmart}>OK</button>
            </div>
          )}
          {smartCollections.map((smart) => (
            <div key={smart.id} className={`library-side-item${currentSmart === smart.id ? ' is-active' : ''}`}>
              {renameDraft?.kind === 'smart' && renameDraft.id === smart.id ? (
                <input
                  autoFocus
                  className="library-side-input"
                  value={renameDraft.name}
                  onChange={(e) => setRenameDraft({ ...renameDraft, name: e.target.value })}
                  onKeyDown={(e) => { if (e.key === 'Enter') commitRename(); if (e.key === 'Escape') setRenameDraft(null); }}
                  onBlur={() => setRenameDraft(null)}
                  data-testid="library-rename-input"
                />
              ) : (
                <button className="library-side-row" onClick={() => showSmartCollection(smart.id)} data-testid="library-smart">
                  {smart.name}
                </button>
              )}
              <span className="library-side-tools">
                <button title={tz('Rename', '重命名')} onClick={() => setRenameDraft({ kind: 'smart', id: smart.id, name: smart.name })} data-testid="library-rename-smart">✎</button>
                <button title={tz('Delete smart collection', '删除智能集合')} onClick={() => void deleteSmartCollectionById(smart.id)}>✕</button>
              </span>
            </div>
          ))}

          {keywords.length > 0 && <div className="library-side-title">{tz('Keywords', '关键字')}</div>}
          {keywords.map((keyword) => (
            <button
              key={keyword.word}
              className={`library-side-row${filters.keyword === keyword.word ? ' is-active' : ''}`}
              onClick={() => setFilters({ keyword: filters.keyword === keyword.word ? null : keyword.word })}
            >
              {keyword.word} <span>{keyword.count}</span>
            </button>
          ))}

          <div className="library-side-title">{tz('Quick filters', '快捷筛选')}</div>
          <button className={`library-side-row${filters.editedOnly ? ' is-active' : ''}`} onClick={() => setFilters({ editedOnly: !filters.editedOnly })}>
            {tz('Edited only', '仅已修改')}
          </button>
        </aside>

        <div
          className="library-grid"
          ref={gridRef}
          onScroll={onGridScroll}
          data-testid="library-grid"
          style={{
            ['--library-thumb' as string]: `${thumbSize}px`,
            gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
          }}
        >
          {inCollection && selection.length > 0 && (
            <div className="library-collection-bar">
              {tz('Collection', '集合')}: {inCollection.name}
              <button className="library-btn" onClick={() => void addSelectionToCollection(inCollection.id)} data-testid="library-add-to-collection">
                ＋ {tz('Add selection', '加入所选')}
              </button>
              <button className="library-btn" disabled={selection.length < 2} onClick={() => void syncDevelopSettings()} data-testid="library-sync-inline">
                {tz('Sync Settings', '同步修改设置')}
              </button>
            </div>
          )}
          {virtualWindow.topSpacerPx > 0 && (
            <div className="library-virtual-spacer" aria-hidden="true" style={{ height: `${virtualWindow.topSpacerPx}px` }} />
          )}
          {visibleSlice.map((entry) => (
            <div
              key={entry.path}
              className={`library-cell${selected.has(entry.path) ? ' is-selected' : ''}`}
              data-path={entry.path}
              data-testid="library-cell"
              onClick={(e) => onCellClick(e, entry.path)}
              onDoubleClick={() => void openSelection(doubleClickSet.current.includes(entry.path) ? doubleClickSet.current : [entry.path], entry.path)}
            >
              <div className="library-thumb">
                {thumbs[entry.path]
                  ? <img src={thumbs[entry.path]} alt={entry.name} draggable={false} />
                  : <div className="library-thumb-missing">{tz('No preview', '无预览')}</div>}
                {entry.flag === 'pick' && <span className="library-flag library-flag-pick">{tz('Pick', '留用')}</span>}
                {entry.flag === 'reject' && <span className="library-flag library-flag-reject">{tz('Reject', '排除')}</span>}
                {entry.edited && <span className="library-flag library-flag-edited">{tz('Edited', '已修改')}</span>}
                <div className={'library-rating' + (entry.rating ? ' has-rating' : '')}
                  onClick={(e) => e.stopPropagation()} onDoubleClick={(e) => e.stopPropagation()}
                  onKeyDown={(e) => e.stopPropagation()}>
                  <RatingButtons value={entry.rating} onChange={(r) => void setRating(r, [entry.path])} label={tz('Rating', '星级')} />
                </div>
              </div>
              <div className="library-cell-footer">
                <span className="library-dot" data-label={entry.label} style={{ background: labelColor(entry.label), display: entry.label === 'none' ? 'none' : undefined }} />
                <span className="library-cell-name" title={entry.path}>{entry.name || baseName(entry.path)}</span>
                <PhotoMarksMenu entry={entry} />
              </div>
            </div>
          ))}
          {virtualWindow.bottomSpacerPx > 0 && (
            <div className="library-virtual-spacer" aria-hidden="true" style={{ height: `${virtualWindow.bottomSpacerPx}px` }} />
          )}
          {entries.length === 0 && (
            <div className="library-empty">
              <div className="library-empty-title">{tz('No photographs', '没有照片')}</div>
              <div className="library-empty-hint">
                {total === 0
                  ? tz('Open a photo to edit, or import a folder to browse a shoot.', '打开照片开始编辑，或导入文件夹挑选一组照片。')
                  : tz('Nothing matches the current filters.', '没有照片匹配当前筛选。')}
              </div>
              {total === 0 && (
                <div className="empty-actions">
                  <button className="library-btn is-primary" onClick={() => void openFilesDialog()}>{tz('Open photos…', '打开照片…')}</button>
                  <button className="library-btn" onClick={() => void importFolderDialog()} data-testid="library-empty-import">{tz('Import a folder…', '导入文件夹…')}</button>
                </div>
              )}
            </div>
          )}
        </div>

        <MetadataPanel entries={catalog.entries} selection={selection} />
      </div>
      <div className="library-footer">
        <span>{selection.length > 0 ? `${selection.length} ${tz('selected', '项已选')}` : tz('Nothing selected', '未选择')}</span>
        {busy && <span className="library-busy">{busy}{progress ? ` ${Math.round((progress.done / Math.max(1, progress.total)) * 100)}%` : ''}</span>}
        <span className="library-hint">{tz('Double-click to develop · 1–5 rate · P/X/U flag · Delete removes from catalog', '双击进入编辑 · 1–5 打分 · P/X/U 旗标 · Delete 从图库移除')}</span>
        {error && <button className="library-error" onClick={clearError}>{error} ✕</button>}
      </div>
      {importOpen && <ImportDialog onClose={() => setImportOpen(false)} />}
      <Dialog.Root open={!!loupeEntry} onOpenChange={setLoupeOpen}>
        {loupeEntry && <Dialog.Portal>
          <Dialog.Overlay className="library-review-scrim" />
          <Dialog.Content className="library-review" data-testid="library-loupe"
            onCloseAutoFocus={(event) => { event.preventDefault(); loupeButton.current?.focus(); }}>
            <div className="library-review-header">
              <Dialog.Title title={loupeEntry.path}>{loupeEntry.name}</Dialog.Title>
              <Dialog.Description hidden>{tz('Library photo preview', '图库照片预览')}</Dialog.Description>
              <button type="button" className="library-btn" aria-label={tz('Previous photograph', '上一张照片')}
                disabled={loupeIndex === 0} onClick={() => moveSelection(-1)}>←</button>
              <span>{loupeIndex + 1} / {entries.length}</span>
              <button type="button" className="library-btn" aria-label={tz('Next photograph', '下一张照片')}
                disabled={loupeIndex + 1 === entries.length} onClick={() => moveSelection(1)}>→</button>
              <Dialog.Close className="library-btn">{tz('Close', '关闭')}</Dialog.Close>
            </div>
            <LibraryReviewPreview key={loupeEntry.path} entry={loupeEntry} />
          </Dialog.Content>
        </Dialog.Portal>}
      </Dialog.Root>
      {reviewMode && (
        <LibraryCompareDialog key={reviewMode} mode={reviewMode} entries={reviewMode === 'compare' ? compareEntries.slice(0, 2) : compareEntries}
          onClose={() => setReviewMode(null)} onReturnFocus={() => reviewButton.current?.focus()}
          onExclude={(path) => { toggleSelection(path); if (compareEntries.length <= 1) setReviewMode(null); }}
          onMoveCandidate={(delta) => moveSelection(delta, referencePath ?? undefined)} />
      )}
    </div>
  );
}
