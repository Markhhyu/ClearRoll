// LibraryView.tsx — the persistent catalog browser (the library grid).
//
// The originals stay where the user keeps them; this window only reads the
// catalog and the preview thumbnails. Double-clicking a photograph opens it in
// the editor exactly like File › Open, with the visible page in the filmstrip.

import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import * as Menu from '@radix-ui/react-dropdown-menu';
import * as Dialog from '@radix-ui/react-dialog';
import type { ImportFormat } from '@shared/fileTypes';
import type { MouseEvent as ReactMouseEvent, RefObject } from 'react';
import { useFlow } from '../state/photoFlow';
import { SyncPreviewButton } from './SyncPreview';
import { LibraryStylePreview } from './PhotoFlow';
import { t, type StringKey } from '../i18n';
import { importFolderDialog, openFilesDialog } from './actions';
import { Import } from '../controls/icons';
import { HelpTip } from '../controls/HelpTip';
import { baseName, platform } from '../platform';
import { importPreviews, useSession } from '../state/session';
import { PreviewBuildStatus } from './PreviewBuildStatus';
import { LibraryReviewPreview } from './LibraryReviewPreview';
import { LibraryCompareDialog, type LibraryReviewMode } from './LibraryCompareDialog';
import { ProjectDesk, ProjectPicker } from './ProjectDesk';
import { isProject, type ProjectTarget } from '@shared/creativeProject';
import { LibraryFolderTree } from './LibraryFolderTree';
import { LIBRARY_THUMB_SIZE, settingsStore, useSettings } from '../state/settings';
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
  type LibraryState,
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
  libraryCollections,
  libraryPhotos,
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
const LABELS: { value: ColorLabel; label: StringKey }[] = [
  { value: 'none', label: 'exportPage.none2' },
  { value: 'red', label: 'curveRed' },
  { value: 'yellow', label: 'leftRail.yellow' },
  { value: 'green', label: 'curveGreen' },
  { value: 'blue', label: 'curveBlue' },
  { value: 'purple', label: 'filmstrip.purple' },
];

/** Five clickable stars; clicking the current value clears the rating. */
function RatingButtons({ value, onChange, label }: { value: number | null; onChange: (next: Rating) => void; label: string }) {
  return (
    <span className="mark-stars" role="group" aria-label={label}>
      {([1, 2, 3, 4, 5] as const).map((n) => (
        <button key={n} type="button" className={`mark-star${value !== null && n <= value ? ' is-on' : ''}`}
          aria-label={t('libraryView.star', { value: n })} aria-pressed={value !== null && n <= value}
          onClick={() => onChange((value === n ? 0 : n) as Rating)}>★</button>
      ))}
    </span>
  );
}

const FLAGS: { value: Flag; label: StringKey }[] = [
  { value: 'pick', label: 'libraryView.pick' },
  { value: 'reject', label: 'libraryView.reject' },
  { value: 'none', label: 'exportPage.none2' },
];
function FlagButtons({ value, onChange }: { value: Flag | null; onChange: (next: Flag) => void }) {
  return (
    <span className="mark-flags">
      {FLAGS.map((o) => (
        <button key={o.value} type="button" className={`mark-flag is-${o.value}${value === o.value ? ' is-on' : ''}`}
          aria-pressed={value === o.value} title={t(o.label)}
          onClick={() => onChange(o.value)}>{t(o.label)}</button>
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
          aria-label={t(l.label)} aria-pressed={value === l.value} title={t(l.label)}
          onClick={() => onChange(l.value)} />
      ))}
    </span>
  );
}

const PhotoMarksMenu = memo(function PhotoMarksMenu({ entry }: { entry: CatalogEntry }) {
  useSettings((s) => s.language);
  const label = t('libraryView.mark', { name: entry.name });
  return <div className="library-mark-menu" onClick={(e) => e.stopPropagation()} onDoubleClick={(e) => e.stopPropagation()}
    onKeyDown={(e) => e.stopPropagation()}>
    <Menu.Root>
      <Menu.Trigger asChild><button type="button" className="library-more" aria-label={label} title={label}>⋯</button></Menu.Trigger>
      <Menu.Portal><Menu.Content className="menu library-marks-popup" align="end" sideOffset={4} collisionPadding={8}
        onEscapeKeyDown={(event) => event.stopPropagation()}>
        <Menu.Label className="menu-label">{t('filmstrip.flag')}</Menu.Label>
        <Menu.RadioGroup value={entry.flag} onValueChange={(value) => void setFlag(value as Flag, [entry.path])}>
          {FLAGS.map((flag) => <Menu.RadioItem className="menu-item" key={flag.value} value={flag.value}>
            <Menu.ItemIndicator>✓ </Menu.ItemIndicator>{t(flag.label)}
          </Menu.RadioItem>)}
        </Menu.RadioGroup>
        <Menu.Separator className="menu-sep" />
        <Menu.Label className="menu-label">{t('libraryView.colourLabel')}</Menu.Label>
        <Menu.RadioGroup value={entry.label} onValueChange={(value) => void setColorLabel(value as ColorLabel, [entry.path])}>
          {LABELS.map((item) => <Menu.RadioItem className="menu-item" key={item.value} value={item.value}>
            <Menu.ItemIndicator>✓ </Menu.ItemIndicator>
            <span className="library-menu-swatch" style={{ backgroundColor: labelColor(item.value) }} />
            {t(item.label)}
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
function MetadataPanel({ entries, selection, syncScope, syncHint }: {
  entries: CatalogEntry[]; selection: string[]; syncScope: string; syncHint: string;
}) {
  const pinned = useFlow(s => !!s.source);
  const collapsed = useSettings((s) => s.libraryInfoCollapsed);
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
      <aside id="library-info" hidden={collapsed} className="library-meta" data-testid="library-meta">
        <div className="library-meta-empty">{t('libraryView.selectAPhotographToSeeItsMetadata')}</div>
      </aside>
    );
  }

  if (!single) {
    const first = selected[0]!;
    const sharedRating = selected.every((e) => e.rating === first.rating) ? first.rating : null;
    const sharedFlag = selected.every((e) => e.flag === first.flag) ? first.flag : null;
    const sharedLabel = selected.every((e) => e.label === first.label) ? first.label : null;
    return (
      <aside id="library-info" hidden={collapsed} className="library-meta" data-testid="library-meta">
        <div className="library-meta-title">{selected.length} {t('libraryView.photographsSelected')}</div>
        <div className="library-meta-row" data-testid="library-meta-rating">
          <span>{t('filmstrip.rating')}</span>
          <RatingButtons value={sharedRating} onChange={(r) => void setRating(r, selection)} label={t('filmstrip.rating')} />
        </div>
        <div className="library-meta-row" data-testid="library-meta-flag">
          <span>{t('filmstrip.flag')}</span>
          <FlagButtons value={sharedFlag} onChange={(f) => void setFlag(f, selection)} />
        </div>
        <div className="library-meta-row" data-testid="library-meta-label">
          <span>{t('libraryView.label')}</span>
          <LabelSwatches value={sharedLabel} onChange={(l) => void setColorLabel(l, selection)} />
        </div>
        {!pinned && <div className="library-meta-sub" title={syncHint}>{syncScope}</div>}
        {!pinned && <SyncPreviewButton wide />}
        {!pinned && <div className="inline-action-tip">
          <button className="library-btn library-meta-wide" onClick={() => void syncDevelopSettings()} title={syncHint} data-testid="library-sync">
            {t('libraryView.syncSettings')}
          </button>
          <HelpTip text={t('libraryView.copiesDevelopSettingsFromTheLastSelected')} />
        </div>}
      </aside>
    );
  }

  return (
    <aside id="library-info" hidden={collapsed} className="library-meta" data-testid="library-meta">
      <div className="library-meta-title" title={single.path}>{single.name || baseName(single.path)}</div>
      <div className="library-meta-sub">{single.folder}</div>
      <div className="library-meta-facts">
        <div><span>{t('dateSize')}</span><b>{formatBytes(single.size)}</b></div>
        <div><span>{t('libraryView.modified')}</span><b>{formatDate(single.mtimeMs)}</b></div>
        <div><span>{t('libraryView.imported')}</span><b>{formatDate(single.importedAt)}</b></div>
        {single.shooting?.camera && <div><span>{t('pairSection.camera')}</span><b>{single.shooting.camera}</b></div>}
        {single.shooting?.lens && <div><span>{t('libraryView.lens')}</span><b>{single.shooting.lens}</b></div>}
        {single.shooting?.focalMm && <div><span>{t('libraryView.focalLength')}</span><b>{Number(single.shooting.focalMm.toPrecision(4))} mm</b></div>}
        {single.shooting?.aperture && <div><span>{t('instantCaptionEditor.aperture')}</span><b>f/{Number(single.shooting.aperture.toPrecision(3))}</b></div>}
        {single.shooting?.shutterSeconds && <div><span>{t('instantCaptionEditor.shutter')}</span><b>{
          single.shooting.shutterSeconds < 0.25
            ? `1/${Math.round(1 / single.shooting.shutterSeconds)} s`
            : `${Number(single.shooting.shutterSeconds.toPrecision(3))} s`
        }</b></div>}
        {single.shooting?.iso && <div><span>ISO</span><b>{single.shooting.iso}</b></div>}
        {single.shooting?.fileFormat && <div><span>{t('exportPage.format')}</span><b>{single.shooting.fileFormat}</b></div>}
        {single.filmStock && <div><span>{t('libraryView.filmStock')}</span><b>{stocks.stock(single.filmStock)?.name ?? single.filmStock}</b></div>}
      </div>
      <div className="inline-action-tip">
        <button className="library-btn library-meta-wide" data-testid="library-rename" onClick={() => { setRenameName(single.name); setRenaming(true); }}>
          {t('libraryView.renameOnDisk')}
        </button>
        <HelpTip text={t('libraryView.renamesTheOriginalFileInPlaceSidecar')} />
      </div>
      <div className="library-xmp-actions">
        <button type="button" className="library-btn" data-testid="library-xmp-import"
          onClick={() => void importCatalogXmp(single.path)}>{t('libraryView.importXmp')}</button>
        <button type="button" className="library-btn" data-testid="library-xmp-export"
          onClick={() => void exportCatalogXmp(single.path)}>{t('libraryView.exportXmp')}</button>
      </div>
      <label className="library-meta-field">
        {t('libraryView.title')}
        <input value={title} onChange={(e) => setTitle(e.target.value)} onBlur={saveTitle} onKeyDown={(e) => { if (e.key === 'Enter') saveTitle(); }} data-testid="library-meta-title" />
      </label>
      <label className="library-meta-field">
        {t('libraryView.caption')}
        <textarea value={caption} onChange={(e) => setCaption(e.target.value)} onBlur={saveCaption} rows={3} data-testid="library-meta-caption" />
      </label>
      <div className="library-meta-field">
        {t('libraryView.keywords')}
        <div className="library-keywords">
          {single.keywords.length === 0 && <span className="library-meta-hint">{t('exportPage.none2')}</span>}
          {single.keywords.map((word) => (
            <button
              key={word}
              className="library-keyword"
              title={t('libraryView.removeKeyword')}
              onClick={() => void setEntryMetadata(single.path, { keywords: single.keywords.filter((k) => k !== word) })}
            >
              {word} ✕
            </button>
          ))}
        </div>
        <div className="library-keyword-add">
          <input
            value={keyword}
            placeholder={t('libraryView.addKeyword')}
            onChange={(e) => setKeyword(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') addKeyword(); }}
            data-testid="library-meta-keyword"
          />
          <button className="library-btn" onClick={addKeyword}>＋</button>
        </div>
      </div>
      <div className="library-meta-marks">
        <div className="library-meta-row" data-testid="library-meta-rating">
          <span>{t('filmstrip.rating')}</span>
          <RatingButtons value={single.rating} onChange={(r) => void setRating(r, [single.path])} label={t('filmstrip.rating')} />
        </div>
        <div className="library-meta-row" data-testid="library-meta-flag">
          <span>{t('filmstrip.flag')}</span>
          <FlagButtons value={single.flag} onChange={(f) => void setFlag(f, [single.path])} />
        </div>
        <div className="library-meta-row" data-testid="library-meta-label">
          <span>{t('libraryView.label')}</span>
          <LabelSwatches value={single.label} onChange={(l) => void setColorLabel(l, [single.path])} />
        </div>
      </div>
      {!pinned && <button className="library-btn library-meta-wide" disabled={selection.length < 2} onClick={() => void syncDevelopSettings()} data-testid="library-sync">
        {t('libraryView.syncSettings')}
      </button>}
      {renaming && (
        <div className="library-modal-backdrop" data-testid="library-rename-dialog" onClick={() => setRenaming(false)}>
          <div className="library-modal" onClick={(e) => e.stopPropagation()}>
            <div className="library-modal-title">{t('libraryView.renamePhotograph')}</div>
            <div className="library-modal-body">
              <input
                className="library-rename-input"
                value={renameName}
                autoFocus
                onChange={(e) => setRenameName(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') { void renameEntryFile(single.path, renameName); setRenaming(false); } }}
                data-testid="library-rename-input"
              />
              <div className="library-meta-hint">{t('libraryView.theExtensionIsKeptWhenYouLeave')}</div>
            </div>
            <div className="library-modal-actions">
              <button className="library-btn" onClick={() => setRenaming(false)}>{t('canvas.cancel')}</button>
              <button className="library-btn is-primary" data-testid="library-rename-confirm" onClick={() => { void renameEntryFile(single.path, renameName); setRenaming(false); }}>
                {t('presetSection.rename')}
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
  const [target, setTarget] = useState<ProjectTarget>();
  const [format, setFormat] = useState<ImportFormat>('all');
  const [kind, setKind] = useState<'folder' | 'files'>('folder');

  const [picking, setPicking] = useState(false);
  const locked = picking || !!busy;
  const start = async () => {
    if (locked) return;
    setPicking(true);
    try {
      const title = kind === 'folder' ? t('libraryView.importFolder') : t('libraryView.importPhotos');
      const folder = kind === 'folder' ? await platform().pickFolder(title) : null;
      const paths = kind === 'files' ? await platform().pickFiles(title, format) : folder ? [folder] : [];
      if (paths.length === 0) return;
      await importPaths(paths, format, target);
      const result = libraryStore.getState();
      if (!result.error && !result.failures.length) onClose();
    } catch (e) {
      libraryStore.setState({ error: t('libraryView.couldNotChoosePhotos', { value: String(e) }) });
    } finally {
      setPicking(false);
    }
  };

  return (
    <div className="library-modal-backdrop" data-testid="library-import-dialog" onClick={onClose}>
      <div className="library-modal" role="dialog" aria-modal="true" aria-label={t('libraryView.importPhotographs')}
        onClick={(e) => e.stopPropagation()} onKeyDown={(e) => { e.stopPropagation(); if (e.key === 'Escape') onClose(); }}>
        <div className="library-modal-title">{t('libraryView.importPhotographs')}</div>
        <div className="library-modal-body">
          <label className="library-radio">
            <input type="radio" disabled={locked} checked={kind === 'folder'} onChange={() => setKind('folder')} />
            {t('libraryView.folderIncludesSubFolders')}
          </label>
          <label className="library-radio">
            <input type="radio" disabled={locked} checked={kind === 'files'} onChange={() => setKind('files')} />
            {t('libraryView.individualPhotographs')}
          </label>
          <label className="library-import-format">
            {t('libraryView.fileType')}
            <select value={format} disabled={locked} onChange={(e) => setFormat(e.target.value as ImportFormat)} data-testid="library-import-format">
              <option value="all">{t('libraryView.allSupportedPhotos')}</option>
              <option value="raw">{t('libraryView.rawOnly')}</option>
              <option value="jpeg">{t('libraryView.jpegOnlyJpgJpeg')}</option>
            </select>
          </label>
          <ProjectPicker target={target} onChange={setTarget} disabled={locked} />
          {error && <div role="alert">{error}</div>}
          <div className="library-meta-hint">
            {t('libraryView.photosAreReferencedInPlaceOriginalsAre')}
          </div>
          {busy && (
            <div className="library-progress" data-testid="library-import-progress">
              <span>{busy}{progress ? ` ${Math.round((progress.done / Math.max(1, progress.total)) * 100)}%` : ''}</span>
              <button className="library-btn" onClick={() => cancelImport()} data-testid="library-import-stop">
                {t('exportPage.stop')}
              </button>
            </div>
          )}
          {!busy && failures.length > 0 && (
            <div className="library-import-failures" data-testid="library-import-failures">
              <span>
                {t('libraryView.fileSHadNoReadablePreview', { value: failures.length })}
              </span>
              <button className="library-btn" onClick={() => void importPaths(failures)} data-testid="library-import-retry">
                {t('libraryView.retry')}
              </button>
            </div>
          )}
        </div>
        <div className="library-modal-actions">
          <button className="library-btn" onClick={onClose}>{t('canvas.cancel')}</button>
          <button className="library-btn is-primary" disabled={locked} onClick={() => void start()} data-testid="library-import-start">
            {t('libraryView.choose')}
          </button>
        </div>
      </div>
    </div>
  );
}

export interface LibraryPosition {
  filters: LibraryFilters;
  sort: LibraryState['sort'];
  scrollTop: number;
  path: string | null;
  offset: number | null;
}

export function LibraryView({ positionRef }: { positionRef: RefObject<LibraryPosition | null> }) {
  const catalog = useLibrary((s) => s.catalog);
  const thumbs = useLibrary((s) => s.thumbs);
  const filters = useLibrary((s) => s.filters);
  const sort = useLibrary((s) => s.sort);
  const persistedCatalog = useLibrary((s) => s.persistedCatalog);
  const entries = useLibrary(visibleEntries);
  const photos = useMemo(() => libraryPhotos(catalog.entries), [catalog.entries]);
  const stocks = useSession((s) => s.catalog);
  const { lenses, isoValues, filmStocks } = useMemo(() => {
    const lensSet = new Set<string>();
    const isoSet = new Set<number>();
    const films = new Set<string>();
    for (const { shooting, filmStock } of photos) {
      if (shooting?.lens) lensSet.add(shooting.lens);
      if (shooting?.iso) isoSet.add(shooting.iso);
      if (filmStock) films.add(filmStock);
    }
    return {
      lenses: [...lensSet].sort((a, b) => a.localeCompare(b)),
      isoValues: [...isoSet].sort((a, b) => a - b),
      filmStocks: [...films].map((id) => ({ id, name: stocks.stock(id)?.name ?? id })).sort((a, b) => a.name.localeCompare(b.name)),
    };
  }, [photos, stocks]);
  const picks = useLibrary((s) => s.selection);
  const selection = useMemo(() => {
    const visible = new Set(entries.map(entry => entry.path));
    return picks.filter(path => visible.has(path));
  }, [picks, entries]);
  // Range selection and Select All can move focus independently of the last
  // entry used by syncDevelopSettings. Never describe the anchor as the source.
  const source = picks.at(-1);
  const syncScope = source && picks.length === selection.length
    ? t('syncPreview.scope', { count: picks.length - 1, source: baseName(source) })
    : t('syncPreview.hidden');
  const syncHint = source && picks.length === selection.length ? syncScope + ' · ' + source : syncScope;
  const pinned = useFlow(s => !!s.source);
  const referencePath = useLibrary((s) => s.referencePath);
  const busy = useLibrary((s) => s.busy);
  const progress = useLibrary((s) => s.progress);
  const error = useLibrary((s) => s.error);
  const editorHasPhoto = useSession((s) => !!s.selection);
  const thumbSize = useSettings((s) => s.libraryThumbSize);
  const navigationCollapsed = useSettings((s) => s.libraryNavigationCollapsed);
  const gridRef = useRef<HTMLDivElement>(null);
  const [desk, setDesk] = useState<string | null>(null);
  const importOpen = useLibrary((s) => s.importOpen);
  const [collectionDraft, setCollectionDraft] = useState<string | null>(null);
  const [smartDraft, setSmartDraft] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState<{ kind: 'collection' | 'smart'; id: string; name: string } | null>(null);
  const [loupeOpen, setLoupeOpen] = useState(false);
  const anchorPath = useLibrary(s => s.anchor);
  const current = anchorPath && selection.includes(anchorPath) ? anchorPath : selection.at(-1);
  const loupeIndex = loupeOpen ? entries.findIndex((entry) => entry.path === current) : -1;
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
  const gridAnchor = useRef<{ index: number; offset: number; fraction: number } | null>(null);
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

  // Capture the old layout before React hides either panel. ResizeObserver
  // will measure the new width and restore the row just like thumbnail zoom.
  useLayoutEffect(() => settingsStore.subscribe((next, prev) => {
    if (next.libraryNavigationCollapsed === prev.libraryNavigationCollapsed &&
        next.libraryInfoCollapsed === prev.libraryInfoCollapsed) return;
    const grid = gridRef.current;
    if (!grid) return;
    const rect = grid.getBoundingClientRect();
    const active = libraryStore.getState().anchor;
    const cells = [...grid.querySelectorAll<HTMLElement>('.library-cell')];
    const visible = cells.filter((cell) => {
      const box = cell.getBoundingClientRect();
      return box.bottom > rect.top && box.top < rect.bottom;
    });
    const target = visible.find((cell) => cell.dataset.path === active)
      ?? visible.find((cell) => cell.getBoundingClientRect().top >= rect.top)
      ?? visible[0];
    if (target) {
      gridAnchor.current = { index: Number(target.dataset.index),
        offset: target.getBoundingClientRect().top - rect.top, fraction: 0 };
    }
  }), []);

  // Record a point in the photograph's row, not a percentage of the entire
  // scroll range. The number of rows changes whenever the grid reflows.
  const resizeGrid = useCallback((size: number, wheel?: WheelEvent) => {
    const grid = gridRef.current;
    if (!grid || size === settingsStore.getState().libraryThumbSize) return;
    const rect = grid.getBoundingClientRect();
    const x = wheel?.clientX ?? rect.left + rect.width / 2;
    const y = wheel?.clientY ?? rect.top + rect.height / 2;
    const cell = document.elementFromPoint(x, y)?.closest<HTMLElement>('.library-cell');
    const target = cell && grid.contains(cell) ? cell : [...grid.querySelectorAll<HTMLElement>('.library-cell')].find((el) => {
      const box = el.getBoundingClientRect();
      return box.bottom >= y && box.top < rect.bottom;
    });
    if (target) {
      const box = target.getBoundingClientRect();
      gridAnchor.current = { index: Number(target.dataset.index), offset: y - rect.top,
        fraction: Math.max(0, Math.min(1, (y - box.top) / box.height)) };
    }
    settingsStore.getState().set('libraryThumbSize', size);
  }, []);

  useEffect(() => {
    const grid = gridRef.current;
    if (!grid) return;
    let delta = 0;
    let last = 0;
    const wheel = (event: WheelEvent) => {
      if (!event.ctrlKey || !event.deltaY) return;
      event.preventDefault();
      // Accumulate fine touchpad motion. One mouse notch moves to the next
      // visible column count, skipping slider values that look identical.
      if (event.timeStamp - last > 180 || delta * event.deltaY < 0) delta = 0;
      last = event.timeStamp;
      delta += event.deltaMode === WheelEvent.DOM_DELTA_PIXEL ? event.deltaY : Math.sign(event.deltaY) * 32;
      if (Math.abs(delta) < 32) return;
      const { min, max, step } = LIBRARY_THUMB_SIZE;
      const direction = delta < 0 ? step : -step;
      delta = 0;
      const count = (size: number) => computeGridColumns(innerWidth, size * gridMetrics.uiScale, gridMetrics.gap);
      let next = settingsStore.getState().libraryThumbSize;
      const current = count(next);
      do {
        const size = Math.min(max, Math.max(min, next + direction));
        if (next === size) break;
        next = size;
      } while (count(next) === current);
      resizeGrid(next, event);
    };
    grid.addEventListener('wheel', wheel, { passive: false });
    return () => grid.removeEventListener('wheel', wheel);
  }, [innerWidth, gridMetrics.uiScale, gridMetrics.gap, resizeGrid]);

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

  // The grid unmounts in Develop. Capture its live position before the DOM
  // disappears, even when the last scroll event is still waiting for a frame.
  useLayoutEffect(() => {
    const el = gridRef.current;
    if (!el) return;
    const saved = positionRef.current;
    if (saved?.filters !== filters || saved.sort !== sort) {
      positionRef.current = null;
      el.scrollTop = 0;
      setScrollTop(0);
    }
    return () => {
      const { open, anchor } = libraryStore.getState();
      if (open) return; // Filter changes and StrictMode's mount probe.
      const cell = Array.from(el.querySelectorAll<HTMLElement>('.library-cell'))
        .find((item) => item.dataset.path === anchor);
      const offset = cell ? cell.getBoundingClientRect().top - el.getBoundingClientRect().top : null;
      positionRef.current = { filters, sort, scrollTop: el.scrollTop, path: anchor, offset };
    };
  }, [filters, sort, positionRef]);

  useLayoutEffect(() => {
    const el = gridRef.current;
    if (!el || visibleSlice.length === 0) return;
    const cell = el.querySelector<HTMLElement>('.library-cell');
    if (!cell) return;
    const h = cell.getBoundingClientRect().height;
    if (h > 0 && h !== measuredRowHeight) {
      setMeasuredRowHeight(h);
      return;
    }
    // Only restore after measuring the real columns and row height. A resize
    // or a filmstrip selection change can move the photo to a different row.
    if (!h) return;
    const saved = positionRef.current;
    positionRef.current = null;
    let anchor = gridAnchor.current;
    gridAnchor.current = null;
    if (saved) {
      const path = libraryStore.getState().anchor;
      const index = entries.findIndex((entry) => entry.path === path);
      if (index < 0) {
        el.scrollTop = saved.scrollTop;
        setScrollTop(el.scrollTop);
        return;
      }
      const offset = path === saved.path ? saved.offset : null;
      anchor = { index, offset: offset ?? (el.clientHeight - h) / 2, fraction: 0 };
    }
    if (!anchor) return;
    const bar = el.querySelector('.library-collection-bar');
    const top = gridMetrics.paddingTop + (bar ? bar.getBoundingClientRect().height + gridMetrics.gap : 0);
    const rowTop = top + Math.floor(anchor.index / columns) * (h + gridMetrics.gap);
    // Keep the whole card visible even near the upper and lower edges.
    const desired = anchor.offset - anchor.fraction * h;
    const margin = Math.min(gridMetrics.paddingTop, Math.max(0, (el.clientHeight - h) / 2));
    const offset = Math.max(margin, Math.min(desired, el.clientHeight - h - margin));
    el.scrollTop = rowTop - offset;
    setScrollTop(el.scrollTop);
  }, [visibleSlice.length, columns, thumbSize, innerWidth, measuredRowHeight, gridMetrics, positionRef, entries]);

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
  const folders = useMemo(() => folderTree(photos), [photos]);
  const keywords = useMemo(() => keywordGroups(photos), [photos]);
  const collections = useMemo(() => libraryCollections(catalog.collections, photos), [catalog.collections, photos]);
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
    const index = list.findIndex((entry) => entry.path === current);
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
  }, [current, columns, rowHeight, gridMetrics]);

  const openLoupe = useCallback(() => {
    const list = visibleEntries();
    if (!list[0]) return;
    if (!list.some((entry) => entry.path === current)) moveSelection(0);
    setLoupeOpen(true);
  }, [current, moveSelection]);

  const openReview = useCallback((mode: LibraryReviewMode) => {
    const list = visibleEntries();
    if (mode === 'reference') {
      if (!referencePath || !catalog.entries.some((entry) => entry.path === referencePath)) return;
      const candidate = list.find((entry) => entry.path === current && entry.path !== referencePath)
        ?? list.find((entry) => entry.path !== referencePath);
      if (!candidate) return;
      selectOnly(candidate.path);
    } else {
      const selectedPaths = new Set(selection);
      if (list.filter((entry) => selectedPaths.has(entry.path)).length < 2) return;
    }
    setReviewMode(mode);
  }, [catalog.entries, selection, referencePath, current]);

  // Keyboard: arrows move the selection, 1–5 rate, P/X/U flag, Delete removes
  // from the catalog, Enter opens, Esc returns to the editor.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || importOpen || document.querySelector('.library-marks-popup, .library-modal-backdrop, .flow-dialog')) return;
      const target = event.target as HTMLElement | null;
      if (target && (['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.isContentEditable)) return;
      const marks = loupeOpen ? (loupeEntry ? [loupeEntry.path] : []) : selection;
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
      if (!plain && !((event.ctrlKey || event.metaKey) && key === 'a')) return;
      if (event.key === 'Escape') {
        if (loupeOpen) { setLoupeOpen(false); return; }
        clearSelection();
        if (editorHasPhoto) setLibraryOpen(false);
      } else if (event.key === 'ArrowRight') moveSelection(1);
      else if (event.key === 'ArrowLeft') moveSelection(-1);
      else if (event.key === 'ArrowDown') moveSelection(loupeOpen ? 1 : columns);
      else if (event.key === 'ArrowUp') moveSelection(loupeOpen ? -1 : -columns);
      else if (event.key === 'Enter' && target?.tagName !== 'BUTTON') void openSelection(selection, current);
      else if (/^[0-5]$/.test(event.key)) void setRating(Number(event.key) as Rating, marks);
      else if (event.key === 'p' || event.key === 'P') void setFlag('pick', marks);
      else if (event.key === 'x' || event.key === 'X') void setFlag('reject', marks);
      else if (event.key === 'u' || event.key === 'U') void setFlag('none', marks);
      else if (!loupeOpen && (event.key === 'Delete' || event.key === 'Backspace')) void removeFromCatalog(marks);
      else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'a') { event.preventDefault(); selectAll(); }
      else return;
      event.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [current, selection, editorHasPhoto, importOpen, columns, loupeOpen, loupeEntry, moveSelection, openLoupe, openReview, reviewMode]);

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
    if (name) void createCollectionFromSelection(name, selection);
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

  const total = photos.length;
  const reference = referencePath ? catalog.entries.find((entry) => entry.path === referencePath) : undefined;
  const compareEntries = reviewMode === 'reference'
    ? [reference, entries.find((entry) => entry.path === current)].filter((entry) => entry !== undefined)
    : reviewMode ? entries.filter((entry) => selected.has(entry.path)) : [];
  return (
    <div className="library" data-testid="library">
      <div className="library-toolbar">
        <button className="library-btn" onClick={() => setImportOpen(true)} data-testid="library-import">
          <Import /> {t('libraryView.import')}
        </button>
        <button ref={loupeButton} type="button" className="library-btn" disabled={!entries.length}
          title="E" onClick={openLoupe} data-testid="library-open-loupe">{t('libraryView.loupe')}</button>
        <Menu.Root>
          <Menu.Trigger asChild>
            <button ref={reviewButton} type="button" className="library-btn" data-testid="library-review-menu">{t('libraryView.review')}</button>
          </Menu.Trigger>
          <Menu.Portal>
            <Menu.Content className="menu library-marks-popup" align="start" sideOffset={4}>
              <Menu.Item className="menu-item" disabled={selection.length < 2} onSelect={() => openReview('compare')}>
                {t('libraryCompareDialog.compare')} <kbd>C</kbd>
              </Menu.Item>
              <Menu.Item className="menu-item" disabled={selection.length < 2} onSelect={() => openReview('survey')}>
                {t('libraryCompareDialog.survey')} <kbd>N</kbd>
              </Menu.Item>
              <Menu.Separator className="menu-sep" />
              <Menu.Item className="menu-item" disabled={!selection.length} data-testid="library-review-pin"
                onSelect={() => setLibraryReference(current ?? null)}>
                {t('libraryView.setAsReference')}
              </Menu.Item>
              <Menu.Item className="menu-item" data-testid="library-reference-open"
                disabled={!reference || !entries.some((entry) => entry.path !== referencePath)}
                onSelect={() => openReview('reference')}>{t('libraryCompareDialog.referenceView')}</Menu.Item>
              {reference && <Menu.Item className="menu-item" onSelect={() => setLibraryReference(null)}>{t('libraryView.clearReference')}</Menu.Item>}
            </Menu.Content>
          </Menu.Portal>
        </Menu.Root>
        <input
          className="library-search"
          placeholder={t('libraryView.searchNameFolderTitleOrCaption')}
          value={filters.search}
          onChange={(e) => setFilters({ search: e.target.value })}
          data-testid="library-search"
        />
        <label className="library-filter">
          {t('libraryView.stars')}
          <select value={filters.ratingMin} onChange={(e) => setFilters({ ratingMin: Number(e.target.value) as Rating })} data-testid="library-rating-filter">
            {RATING_OPTIONS.map((r) => <option key={r} value={r}>{r === 0 ? t('filmstrip.any') : `${r}★+`}</option>)}
          </select>
        </label>
        <label className="library-filter">
          {t('filmstrip.flag')}
          <select value={filters.flag} onChange={(e) => setFilters({ flag: e.target.value as LibraryFilters['flag'] })} data-testid="library-flag-filter">
            <option value="all">{t('libraryView.all')}</option>
            <option value="pick">{t('libraryView.picked')}</option>
            <option value="reject">{t('libraryView.rejected')}</option>
            <option value="none">{t('libraryView.unflagged')}</option>
          </select>
        </label>
        <label className="library-filter">
          {t('libraryView.label')}
          <select value={filters.label} onChange={(e) => setFilters({ label: e.target.value as LibraryFilters['label'] })} data-testid="library-label-filter">
            <option value="all">{t('libraryView.all')}</option>
            {LABELS.filter((l) => l.value !== 'none').map((l) => <option key={l.value} value={l.value}>{t(l.label)}</option>)}
            <option value="none">{t('exportPage.none2')}</option>
          </select>
        </label>
        <label className="library-filter">
          {t('libraryView.lens')}
          <select className="library-lens-filter" value={filters.lens ?? ''} onChange={(e) => setFilters({ lens: e.target.value || undefined })}
            disabled={!lenses.length && !filters.lens} data-testid="library-lens-filter">
            <option value="">{t('filmstrip.any')}</option>
            {filters.lens && !lenses.includes(filters.lens) && <option value={filters.lens}>{filters.lens}</option>}
            {lenses.map((lens) => <option key={lens} value={lens}>{lens}</option>)}
          </select>
        </label>
        <label className="library-filter">
          ISO
          <select value={filters.iso ?? ''} onChange={(e) => setFilters({ iso: e.target.value ? Number(e.target.value) : undefined })}
            disabled={!isoValues.length && filters.iso === undefined} data-testid="library-iso-filter">
            <option value="">{t('filmstrip.any')}</option>
            {filters.iso !== undefined && !isoValues.includes(filters.iso) && <option value={filters.iso}>{filters.iso}</option>}
            {isoValues.map((iso) => <option key={iso} value={iso}>{iso}</option>)}
          </select>
        </label>
        <label className="library-filter">
          {t('libraryView.filmStock')}
          <select className="library-lens-filter" value={filters.filmStock ?? ''} onChange={(e) => setFilters({ filmStock: e.target.value || undefined })}
            disabled={!filmStocks.length && !filters.filmStock} data-testid="library-film-stock-filter">
            <option value="">{t('filmstrip.any')}</option>
            {filters.filmStock && !filmStocks.some(({ id }) => id === filters.filmStock) && <option value={filters.filmStock}>{filters.filmStock}</option>}
            {filmStocks.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>
        <label className="library-filter">
          {t('dateSize')}
          <input type="range" {...LIBRARY_THUMB_SIZE} value={thumbSize} title={`${thumbSize}px · ${t('libraryView.zoomHint')}`}
            onChange={(e) => resizeGrid(Number(e.target.value))}
            data-testid="library-thumb-size" />
        </label>
        <label className="library-filter">
          {t('libraryView.sort')}
          <select value={`${sort.key}:${sort.descending ? 'desc' : 'asc'}`} onChange={(e) => {
            const [key, dir] = e.target.value.split(':');
            setSort({ key: key as typeof sort.key, descending: dir === 'desc' });
          }} data-testid="library-sort">
            <option value="captured:desc">{t('libraryView.captured')}</option>
            <option value="captured:asc">{t('libraryView.captured2')}</option>
            <option value="date:desc">{t('libraryView.date')}</option>
            <option value="date:asc">{t('libraryView.date2')}</option>
            <option value="imported:desc">{t('libraryView.imported2')}</option>
            <option value="name:asc">{t('libraryView.name')}</option>
            <option value="name:desc">{t('libraryView.name2')}</option>
            <option value="rating:desc">{t('libraryView.stars2')}</option>
            <option value="folder:asc">{t('libraryView.folder')}</option>
          </select>
        </label>
        <span className="library-count" data-testid="library-count">{entries.length} / {inCollection?.project ? inCollection.paths.length : total}</span>
      </div>
      <PreviewBuildStatus queue={importPreviews} />
      <div className="library-body">
        <aside id="library-navigation" hidden={navigationCollapsed} className="library-side">
          <button className={`library-side-row${!currentFolder && !currentCollection && !currentSmart ? ' is-active' : ''}`} onClick={showAllPhotographs} data-testid="library-all">
            {t('libraryView.allPhotographs')} <span>{total}</span>
          </button>

          <button className="library-side-row" data-testid="sample-open" onClick={() => setDesk('@samples')}>
            {t('samples.title')} <span>{catalog.entries.length - total}</span>
          </button>
          <button className="library-side-row" data-testid="project-open" onClick={() => setDesk(currentCollection ?? '')}>
            {t('project.title')} <span>{collections.filter(isProject).length}</span>
          </button>
          {catalog.collections.filter(isProject).map((c) => (
            <button key={c.id} className={'library-side-row' + (c.id === currentCollection ? ' is-active' : '')}
              onClick={() => setDesk(c.id)}>{c.name}<span>{c.paths.length}</span></button>
          ))}
          <div className="library-side-title">{t('libraryFolderTree.folders')}</div>
          <LibraryFolderTree nodes={folders} current={currentFolder} onSelect={showFolder} />

          <div className="library-side-title">
            {t('libraryView.collections')}
            <button className="library-side-add" title={t('libraryView.newCollectionFromSelection')} onClick={() => setCollectionDraft('')} data-testid="library-new-collection">＋</button>
          </div>
          {collectionDraft !== null && (
            <div className="library-draft">
              <input
                autoFocus
                value={collectionDraft}
                placeholder={t('libraryView.collectionName')}
                onChange={(e) => setCollectionDraft(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') submitCollection(); if (e.key === 'Escape') setCollectionDraft(null); }}
                data-testid="library-collection-name"
              />
              <button className="library-btn" onClick={submitCollection}>OK</button>
            </div>
          )}
          {collections.filter((c) => !c.project).map((collection) => (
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
                <button title={t('libraryView.removeSelectionFromCollection')} onClick={() => void removeSelectionFromCollection(collection.id, selection)}>−</button>
                <button title={t('presetSection.rename')} onClick={() => setRenameDraft({ kind: 'collection', id: collection.id, name: collection.name })} data-testid="library-rename-collection">✎</button>
                <button title={t('libraryView.deleteCollection')} onClick={() => void deleteCollectionById(collection.id)}>✕</button>
              </span>
            </div>
          ))}

          <div className="library-side-title">
            {t('libraryView.smartCollections')}
            <button className="library-side-add" title={t('libraryView.saveCurrentFiltersAsASmartCollection')} onClick={() => setSmartDraft('')} data-testid="library-new-smart">＋</button>
          </div>
          {smartDraft !== null && (
            <div className="library-draft">
              <input
                autoFocus
                value={smartDraft}
                placeholder={t('libraryView.smartCollectionName')}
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
                <button title={t('presetSection.rename')} onClick={() => setRenameDraft({ kind: 'smart', id: smart.id, name: smart.name })} data-testid="library-rename-smart">✎</button>
                <button title={t('libraryView.deleteSmartCollection')} onClick={() => void deleteSmartCollectionById(smart.id)}>✕</button>
              </span>
            </div>
          ))}

          {keywords.length > 0 && <div className="library-side-title">{t('libraryView.keywords')}</div>}
          {keywords.map((keyword) => (
            <button
              key={keyword.word}
              className={`library-side-row${filters.keyword === keyword.word ? ' is-active' : ''}`}
              onClick={() => setFilters({ keyword: filters.keyword === keyword.word ? null : keyword.word })}
            >
              {keyword.word} <span>{keyword.count}</span>
            </button>
          ))}

          <div className="library-side-title">{t('libraryView.quickFilters')}</div>
          <button className={`library-side-row${filters.editedOnly ? ' is-active' : ''}`} onClick={() => setFilters({ editedOnly: !filters.editedOnly })}>
            {t('libraryView.editedOnly')}
          </button>
        </aside>

        <div
          className="library-grid"
          ref={gridRef}
          onScroll={onGridScroll}
          data-testid="library-grid"
          style={{
            // Reserve room for the card footer and grid padding at large zoom.
            ['--library-grid-height' as string]: `${gridMetrics.height - 2 * gridMetrics.paddingTop}px`,
            ['--library-thumb' as string]: `${thumbSize}px`,
            gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
          }}
        >
          {inCollection && !inCollection.project && selection.length > 0 && (
            <div className="library-collection-bar">
              {t('libraryView.collection')}: {inCollection.name}
              <button className="library-btn" onClick={() => void addSelectionToCollection(inCollection.id, selection)} data-testid="library-add-to-collection">
                ＋ {t('libraryView.addSelection')}
              </button>
              {!pinned && selection.length > 1 && <SyncPreviewButton />}
              {!pinned && <button className="library-btn" disabled={selection.length < 2} onClick={() => void syncDevelopSettings()} title={syncHint} data-testid="library-sync-inline">
                {t('libraryView.syncSettings')}
              </button>}
            </div>
          )}
          {virtualWindow.topSpacerPx > 0 && (
            <div className="library-virtual-spacer" aria-hidden="true" style={{ height: `${virtualWindow.topSpacerPx}px` }} />
          )}
          {visibleSlice.map((entry, index) => (
            <div
              key={entry.path}
              className={`library-cell${selected.has(entry.path) ? ' is-selected' : ''}`}
              data-path={entry.path}
              aria-current={entry.path === current ? 'true' : undefined}
              data-index={virtualWindow.startIndex + index}
              data-testid="library-cell"
              onClick={(e) => onCellClick(e, entry.path)}
              onDoubleClick={() => void openSelection(doubleClickSet.current.includes(entry.path) ? doubleClickSet.current : [entry.path], entry.path)}
            >
              <div className="library-thumb">
                {thumbs[entry.path]
                  ? <img src={thumbs[entry.path]} alt={entry.name} draggable={false} />
                  : <div className="library-thumb-missing">{t('libraryView.noPreview')}</div>}
                {entry.flag === 'pick' && <span className="library-flag library-flag-pick">{t('libraryView.pick')}</span>}
                {entry.flag === 'reject' && <span className="library-flag library-flag-reject">{t('libraryView.reject')}</span>}
                {entry.edited && <span className="library-flag library-flag-edited">{t('libraryView.edited')}</span>}
                <div className={'library-rating' + (entry.rating ? ' has-rating' : '')}
                  onClick={(e) => e.stopPropagation()} onDoubleClick={(e) => e.stopPropagation()}
                  onKeyDown={(e) => e.stopPropagation()}>
                  <RatingButtons value={entry.rating} onChange={(r) => void setRating(r, [entry.path])} label={t('filmstrip.rating')} />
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
              <div className="library-empty-title">{t('libraryView.noPhotographs')}</div>
              <div className="library-empty-hint">
                {total === 0
                  ? t('libraryView.openAPhotoToEditOrImport')
                  : t('libraryView.nothingMatchesTheCurrentFilters')}
              </div>
              {total === 0 && (
                <div className="empty-actions">
                  <button className="library-btn is-primary" onClick={() => void openFilesDialog()}>{t('canvas.openPhotos')}</button>
                  <button className="library-btn" onClick={() => void importFolderDialog()} data-testid="library-empty-import">{t('libraryView.importAFolder')}</button>
                </div>
              )}
            </div>
          )}
        </div>

        <MetadataPanel entries={catalog.entries} selection={selection} syncScope={syncScope} syncHint={syncHint} />
      </div>
      <div className="library-footer">
        <LibraryStylePreview />
        <span>{selection.length > 0 ? `${selection.length} ${t('libraryView.selected')}` : t('libraryView.nothingSelected')}</span>
        {busy && <span className="library-busy">{busy}{progress ? ` ${Math.round((progress.done / Math.max(1, progress.total)) * 100)}%` : ''}</span>}
        <span className="library-hint">{t('libraryView.doubleClickToDevelop15Rate')}</span>
        {error && <button className="library-error" onClick={clearError}>{error} ✕</button>}
      </div>
      {desk !== null && <ProjectDesk initial={desk} onClose={() => setDesk(null)} />}
      {importOpen && <ImportDialog onClose={() => setImportOpen(false)} />}
      <Dialog.Root open={!!loupeEntry} onOpenChange={setLoupeOpen}>
        {loupeEntry && <Dialog.Portal>
          <Dialog.Overlay className="library-review-scrim" />
          <Dialog.Content className="library-review" data-testid="library-loupe"
            onCloseAutoFocus={(event) => { event.preventDefault(); loupeButton.current?.focus(); }}>
            <div className="library-review-header">
              <Dialog.Title title={loupeEntry.path}>{loupeEntry.name}</Dialog.Title>
              <Dialog.Description hidden>{t('libraryView.libraryPhotoPreview')}</Dialog.Description>
              <button type="button" className="library-btn" aria-label={t('libraryView.previousPhotograph')}
                disabled={loupeIndex === 0} onClick={() => moveSelection(-1)}>←</button>
              <span>{loupeIndex + 1} / {entries.length}</span>
              <button type="button" className="library-btn" aria-label={t('libraryView.nextPhotograph')}
                disabled={loupeIndex + 1 === entries.length} onClick={() => moveSelection(1)}>→</button>
              <Dialog.Close className="library-btn">{t('collageDialog.close')}</Dialog.Close>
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
