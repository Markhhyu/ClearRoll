import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useState } from 'react';
import { GROUP_PATHS } from '@shared/clipboard';
import { t, type StringKey } from '../i18n';
import { baseName } from '../platform';
import { libraryStore } from '../state/library';
import { deselectSyncTargets, previewLibrarySync, type SyncPreview } from '../state/syncPreview';
import './syncPreview.css';

type Row = SyncPreview['rows'][number];
const pageSize = 24;
type Change = Row['changes'][number];
type Detail = NonNullable<Change['details']>[number];

function detailName(detail: Detail) {
  if (detail.kind === 'hsl') {
    const axis = { hue: 'gradeTab.hue', sat: 'syncPreview.field.saturation', lum: 'hslMixer.lightness' } as const;
    return t(`hslMixer.band.${detail.band}`) + ' · ' + t(axis[detail.axis]);
  }
  if (detail.kind === 'wheel') {
    const zone = { master: 'gradeTab.master', shadows: 'exposureShadows',
      midtones: 'balanceMidtones', highlights: 'exposureHighlights' } as const;
    const axis = { hue: 'gradeTab.hue', saturation: 'exposureSaturation', luminance: 'gradeTab.luminance' } as const;
    return t(zone[detail.zone]) + ' · ' + t(axis[detail.axis]);
  }
  if (detail.kind === 'balance') return t('colorBalance.balance');
  if (detail.kind === 'vignette') return t(detail.axis === 'amount' ? 'filmTab.amount' : 'syncPreview.field.midpoint');
  if (detail.kind === 'zone') {
    const zone = { highlights: 'curveParamHighlights', lights: 'curveParamLights',
      darks: 'curveParamDarks', shadows: 'curveParamShadows' } as const;
    return t(zone[detail.zone]);
  }
  const channel = { red: 'curveRed', green: 'curveGreen', blue: 'curveBlue', luma: 'curveLuma' } as const;
  return detail.channel === 'rgb' ? 'RGB' : t(channel[detail.channel]);
}

const focus = [
  { label: 'clipExposure', paths: [...GROUP_PATHS.exposure, 'adjustments.exposure'] },
  { label: 'clipWhiteBalance', paths: [...GROUP_PATHS.whiteBalance, 'adjustments.temperature', 'adjustments.tint'] },
  { label: 'syncPreview.field.curves', paths: ['adjustments.curves', 'params.decodeCurve', 'params.decodeCurveText'] },
  { label: 'syncPreview.field.hsl', paths: ['adjustments.hsl'] },
  { label: 'syncPreview.field.colorBalance', paths: ['adjustments.colorBalance'] },
  { label: 'syncPreview.field.vignette', paths: ['adjustments.vignette'] },
] satisfies { label: StringKey; paths: string[] }[];

function filters(rows: Row[]) {
  const saved = rows.filter(row => row.status === 'saved');
  const unavailable = rows.filter(row => !['saved', 'fresh', 'unchanged'].includes(row.status));
  return [
    { id: 'all', title: t('libraryView.allPhotographs'), rows },
    { id: 'saved', title: t('syncPreview.existing'), rows: saved },
    ...focus.map(({ label, paths }) => ({
      id: label, title: t('syncPreview.existing') + ' · ' + t(label),
      rows: saved.filter(row => row.changes.some(change => paths.includes(change.path))),
    })),
    { id: 'unavailable', title: t('syncPreview.cannotCompare'), rows: unavailable },
  ];
}

function valueText(value: string | boolean) {
  return typeof value === 'boolean' ? t(value ? 'syncPreview.on' : 'syncPreview.off') : value;
}

function fieldName(path: string) {
  const field = path === 'adjustments.temperature' ? 'adjustmentsTemperature'
    : path === 'adjustments.tint' ? 'adjustmentsTint' : path.split('.').at(-1);
  const key = ('syncPreview.field.' + field) as StringKey;
  const label = t(key);
  return label === key ? path : label;
}

function Difference({ name, change }: { name: string; change: Change | Detail }) {
  return <div>
    <dt>{name}</dt>
    <dd>{change.before !== undefined && change.after !== undefined
      ? valueText(change.before) + ' → ' + valueText(change.after) : t('syncPreview.changed')}</dd>
  </div>;
}

function Changes({ row, label }: { row: Row; label: string }) {
  const name = <span title={row.path}>{label}{row.variant && ' · ' + row.variant}</span>;
  const status = <span>{t(`syncPreview.${row.status}`)}</span>;
  if (!row.changes.length) return <div className="sync-preview-row">{name}{status}</div>;
  return (
    <details className="sync-preview-changes">
      <summary>{name}{status}</summary>
      <dl>
        {row.changes.map(change => {
          const key = String(change.active) + change.path;
          const layer = row.variant ? t(change.active ? 'syncPreview.active' : 'syncPreview.base') + ' · ' : '';
          const name = layer + fieldName(change.path);
          if (!change.details) return <Difference key={key} name={name} change={change} />;
          return change.details.map(detail => {
            const title = name + ' · ' + detailName(detail);
            return <Difference key={key + title} name={title} change={detail} />;
          });
        })}
      </dl>
    </details>
  );
}

function PreviewBody({ refresh, close }: { refresh: () => void; close: () => void }) {
  const [excluded, setExcluded] = useState<ReadonlySet<string>>(() => new Set<string>());
  const toggle = (path: string) => setExcluded(previous => {
    const next = new Set(previous);
    if (next.has(path)) next.delete(path);
    else next.add(path);
    return next;
  });
  const [filter, setFilter] = useState('all');
  const [report, setReport] = useState<SyncPreview | null>();
  const [limit, setLimit] = useState(pageSize);
  useEffect(() => {
    const controller = new AbortController();
    const { selection, filters, catalog, sort, browseResult } = libraryStore.getState();
    const unsubscribe = libraryStore.subscribe(now => {
      if (!now.open || now.selection !== selection || now.filters !== filters || now.catalog !== catalog ||
          now.sort !== sort || now.browseResult !== browseResult || now.busy) {
        controller.abort();
        setReport(null);
      }
    });
    void previewLibrarySync(controller.signal).then(result => {
      if (!controller.signal.aborted) setReport(result);
    }, () => {
      if (!controller.signal.aborted) setReport(null);
    });
    return () => { controller.abort(); unsubscribe(); };
  }, []);
  if (!report) return <p role="status">{t(report === null ? 'syncPreview.unavailable' : 'syncPreview.loading')}</p>;
  const { source, rows } = report;
  const names = new Set<string>();
  const duplicates = new Set<string>();
  for (const path of [source, ...rows.map(row => row.path)]) {
    const name = baseName(path).toLowerCase();
    if (names.has(name)) duplicates.add(name);
    names.add(name);
  }
  const label = (path: string) => duplicates.has(baseName(path).toLowerCase()) ? path : baseName(path);
  const options = filters(rows);
  if (excluded.size || filter === 'excluded') {
    options.push({ id: 'excluded', title: t('syncPreview.pending'), rows: rows.filter(row => excluded.has(row.path)) });
  }
  const shown = options.find(option => option.id === filter)?.rows ?? rows;
  const saved = rows.filter(row => row.status === 'saved').length;
  const fresh = rows.filter(row => row.status === 'fresh').length;
  const unchanged = rows.filter(row => row.status === 'unchanged').length;
  return <>
    <div className="sync-preview-source" title={source}>{t('syncPreview.source')} · {label(source)}</div>
    <p role="status">{t('syncPreview.summary', { total: rows.length, saved, fresh, unchanged, blocked: rows.length - saved - fresh - unchanged })}</p>
    <div className="sync-preview-tools">
      <label className="library-filter">
        {t('syncPreview.display')}
        <select value={filter} onChange={event => { setFilter(event.target.value); setLimit(pageSize); }}>
          {options.map(option => <option key={option.id} value={option.id} disabled={!option.rows.length}>
            {option.title} ({option.rows.length})
          </option>)}
        </select>
      </label>
      <button className="library-btn" onClick={refresh}>
        {t(excluded.size ? 'syncPreview.refreshReset' : 'dialogs.refresh')}
      </button>
    </div>
    <div key={filter} className="sync-preview-list">
      {shown.slice(0, limit).map(row => (
        <div className="sync-preview-item" key={row.path}>
          <Changes row={row} label={label(row.path)} />
          <label className="sync-preview-exclude">
            <input type="checkbox" checked={excluded.has(row.path)} onChange={() => toggle(row.path)}
              aria-label={t('syncPreview.excludePhoto', { name: label(row.path) })} />
            {t('syncPreview.exclude')}
          </label>
        </div>
      ))}
      {!shown.length && <p>{t('syncPreview.nonePending')}</p>}
      {shown.length > limit && <button className="library-btn" onClick={() => setLimit(limit + pageSize)}>{t('syncPreview.more')}</button>}
    </div>
    <p>{t('syncPreview.footer')}</p>
    <div className="sync-preview-actions">
      <span role="status">{t('syncPreview.selection', { count: excluded.size, left: rows.length - excluded.size })}</span>
      <button className="library-btn" disabled={!excluded.size} onClick={() => {
        if (deselectSyncTargets(report, excluded)) close();
        else setReport(null);
      }}>{t('syncPreview.update')}</button>
    </div>
  </>;
}

export function SyncPreviewButton({ wide = false }: { wide?: boolean }) {
  const [revision, setRevision] = useState(0);
  const [open, setOpen] = useState(false);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger className={wide ? 'library-btn library-meta-wide' : 'library-btn'}>{t('syncPreview.title')}</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="library-modal-backdrop sync-preview-overlay" />
        <Dialog.Content className="library-modal sync-preview">
          <div className="sync-preview-header">
            <Dialog.Title>{t('syncPreview.title')}</Dialog.Title>
            <Dialog.Close className="library-btn">{t('flow.close')}</Dialog.Close>
          </div>
          <Dialog.Description>{t('syncPreview.hint')}</Dialog.Description>
          <PreviewBody key={revision} refresh={() => setRevision(n => n + 1)} close={() => setOpen(false)} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
