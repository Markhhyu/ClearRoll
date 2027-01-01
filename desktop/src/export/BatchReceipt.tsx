import * as Dialog from '@radix-ui/react-dialog';
import { useState } from 'react';
import { t, type StringKey } from '../i18n';
import { hostMessage } from '../i18n/hostMessages';
import type { ExportOutcome } from './exporter';
import type { ProjectCheck } from '../state/library';

export type ReceiptRow = {
  source: string;
  recipeSnapshot?: string;
  projectCheck?: ProjectCheck;
  outcome: ExportOutcome | { kind: 'notStarted' } | { kind: 'interrupted' };
};

const labels = {
  written: 'exportPage.receiptWritten',
  skipped: 'exportPage.receiptSkipped',
  failed: 'exportPage.receiptFailed',
  unconfirmed: 'exportPage.receiptUnconfirmed',
  cancelled: 'exportPage.cancelled',
  notStarted: 'exportPage.receiptNotStarted',
  interrupted: 'exportPage.receiptInterrupted',
} satisfies Record<ReceiptRow['outcome']['kind'], StringKey>;

export function summarizeBatch(rows: ReceiptRow[], batchError: string, projectWarning: string) {
  const counts = { written: 0, skipped: 0, failed: 0, unconfirmed: 0, cancelled: 0, notStarted: 0, interrupted: 0 };
  for (const row of rows) counts[row.outcome.kind]++;
  return { rows, counts, batchError, projectWarning };
}

export type BatchReceipt = ReturnType<typeof summarizeBatch>;

function detail(outcome: ReceiptRow['outcome']) {
  switch (outcome.kind) {
    case 'written': return outcome.path + ' · ' + outcome.width + ' × ' + outcome.height;
    case 'skipped': return t(outcome.reserved ? 'exportPage.skippedReserved' : 'exportPage.skippedExists', { path: outcome.path });
    case 'failed': return hostMessage(outcome.message);
    // This snapshot does not track subsequent checks in the review panel.
    case 'unconfirmed': return outcome.path;
    case 'interrupted': return t('exportPage.receiptCheck');
    default: return null;
  }
}

export function BatchReceiptDialog({ receipt, onClose }: { receipt: BatchReceipt; onClose: () => void }) {
  const [filter, setFilter] = useState('');
  const { rows, counts, batchError, projectWarning } = receipt;
  return <Dialog.Root open onOpenChange={open => { if (!open) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="dialog-overlay export-receipt-overlay" />
      <Dialog.Content className="dialog export-receipt" data-testid="export-receipt">
        <Dialog.Title>{t('exportPage.lastExport')}</Dialog.Title>
        <Dialog.Description>{t('exportPage.receiptHint')}</Dialog.Description>
        {batchError && <p>{batchError}</p>}
        {projectWarning && <p>{projectWarning}</p>}
        <div className="export-receipt-controls">
          <select aria-label={t('exportPage.receiptFilter')} value={filter} onChange={e => setFilter(e.target.value)}>
            <option value="">{t('exportPage.receiptAll', { count: rows.length })}</option>
            {(Object.keys(labels) as (keyof typeof labels)[]).filter(key => counts[key]).map(key =>
              <option key={key} value={key}>{t(labels[key])} ({counts[key]})</option>)}
          </select>
          <Dialog.Close className="btn">{t('collageDialog.close')}</Dialog.Close>
        </div>
        <ol key={filter}>
          {rows.map(({ source, recipeSnapshot, outcome, projectCheck }, index) => (!filter || filter === outcome.kind) && (
            <li key={index} value={index + 1} data-result={outcome.kind}>
              <strong>{t(labels[outcome.kind])}</strong> · {source}
              {recipeSnapshot && <div style={{ whiteSpace: 'pre-line' }}>{recipeSnapshot}</div>}
              <div>{detail(outcome)}</div>
              {projectCheck && <div>{t(`exportPage.registration.${projectCheck}`)}</div>}
            </li>
          ))}
        </ol>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
