import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useState } from 'react';
import { t, type StringKey } from '../i18n';
import { baseName } from '../platform';
import { libraryStore } from '../state/library';
import { previewLibrarySync, type SyncPreview } from '../state/syncPreview';
import './syncPreview.css';

type Row = SyncPreview['rows'][number];
const pageSize = 24;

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

function Changes({ row, label }: { row: Row; label: string }) {
  const name = <span title={row.path}>{label}{row.variant && ' · ' + row.variant}</span>;
  const status = <span>{t(`syncPreview.${row.status}`)}</span>;
  if (!row.changes.length) return <div className="sync-preview-row">{name}{status}</div>;
  return (
    <details className="sync-preview-changes">
      <summary>{name}{status}</summary>
      <dl>
        {row.changes.map(change => (
          <div key={String(change.active) + change.path}>
            <dt>{row.variant && (change.active ? t('syncPreview.active') : t('syncPreview.base')) + ' · '}{fieldName(change.path)}</dt>
            <dd>{change.before !== undefined && change.after !== undefined
              ? valueText(change.before) + ' → ' + valueText(change.after) : t('syncPreview.changed')}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function PreviewBody() {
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
  const { source, rows, variant } = report;
  const names = new Set<string>();
  const duplicates = new Set<string>();
  for (const path of [source, ...rows.map(row => row.path)]) {
    const name = baseName(path).toLowerCase();
    if (names.has(name)) duplicates.add(name);
    names.add(name);
  }
  const label = (path: string) => duplicates.has(baseName(path).toLowerCase()) ? path : baseName(path);
  const saved = rows.filter(row => row.status === 'saved').length;
  const fresh = rows.filter(row => row.status === 'fresh').length;
  const unchanged = rows.filter(row => row.status === 'unchanged').length;
  return <>
    <div className="sync-preview-source" title={source}>{t('syncPreview.source')} · {label(source)}{variant && ' · ' + variant}</div>
    <p role="status">{t('syncPreview.summary', { total: rows.length, saved, fresh, unchanged, blocked: rows.length - saved - fresh - unchanged })}</p>
    <div className="sync-preview-list">
      {rows.slice(0, limit).map(row => <Changes key={row.path} row={row} label={label(row.path)} />)}
      {rows.length > limit && <button className="library-btn" onClick={() => setLimit(limit + pageSize)}>{t('syncPreview.more')}</button>}
    </div>
    <p>{t('syncPreview.footer')}</p>
  </>;
}

export function SyncPreviewButton({ wide = false }: { wide?: boolean }) {
  return (
    <Dialog.Root>
      <Dialog.Trigger className={wide ? 'library-btn library-meta-wide' : 'library-btn'}>{t('syncPreview.title')}</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="library-modal-backdrop sync-preview-overlay" />
        <Dialog.Content className="library-modal sync-preview">
          <div className="sync-preview-header">
            <Dialog.Title>{t('syncPreview.title')}</Dialog.Title>
            <Dialog.Close className="library-btn">{t('flow.close')}</Dialog.Close>
          </div>
          <Dialog.Description>{t('syncPreview.hint')}</Dialog.Description>
          <PreviewBody />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
