import { useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import type { CatalogEntry } from '@shared/catalog';
import { t } from '../i18n';
import { LibraryReviewPreview } from './LibraryReviewPreview';

export type LibraryReviewMode = 'compare' | 'survey' | 'reference';

interface Props {
  mode: LibraryReviewMode;
  entries: readonly CatalogEntry[];
  onClose(): void;
  onReturnFocus(): void;
  onExclude(path: string): void;
  onMoveCandidate(delta: number): void;
}

const PAGE_SIZE = 6;

export function LibraryCompareDialog({ mode, entries, onClose, onReturnFocus, onExclude, onMoveCandidate }: Props) {
  const [pageIndex, setPageIndex] = useState(0);
  const survey = mode === 'survey';
  const reference = mode === 'reference';
  const title = survey ? t('libraryCompareDialog.survey') : reference ? t('libraryCompareDialog.referenceView') : t('libraryCompareDialog.compare');
  const pageCount = Math.max(1, Math.ceil(entries.length / PAGE_SIZE));
  const page = Math.min(pageIndex, pageCount - 1);
  const shown = survey ? entries.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE) : entries;

  const step = (delta: number) => {
    if (reference) onMoveCandidate(delta);
    else setPageIndex(Math.max(0, Math.min(pageCount - 1, page + delta)));
  };

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="library-review-scrim" />
        <Dialog.Content className="library-review" data-testid={`library-${mode}`}
          onCloseAutoFocus={(event) => { event.preventDefault(); onReturnFocus(); }}
          onKeyDown={(event) => {
            if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
              event.preventDefault();
              step(event.key === 'ArrowLeft' ? -1 : 1);
            }
          }}>
          <div className="library-review-header">
            <Dialog.Title>{title}</Dialog.Title>
            <Dialog.Description hidden>{t('libraryCompareDialog.inspectPreviewsFromTheLibrarySelection')}</Dialog.Description>
            {(reference || pageCount > 1) && (
              <>
                <button type="button" className="library-btn"
                  aria-label={reference ? t('libraryCompareDialog.previousCandidate') : t('libraryCompareDialog.previousPage')}
                  disabled={!reference && page === 0} onClick={() => step(-1)}>←</button>
                {survey && <span>{page + 1} / {pageCount}</span>}
                <button type="button" className="library-btn"
                  aria-label={reference ? t('libraryCompareDialog.nextCandidate') : t('libraryCompareDialog.nextPage')}
                  disabled={!reference && page + 1 === pageCount} onClick={() => step(1)}>→</button>
              </>
            )}
            <Dialog.Close className="library-btn">{t('collageDialog.close')}</Dialog.Close>
          </div>
          <div className="library-review-grid" data-survey={survey}>
            {shown.map((entry, index) => (
              <figure className="library-review-panel" key={entry.path}>
                <figcaption>
                  {reference && <span>{index === 0 ? t('libraryCompareDialog.reference') : t('libraryCompareDialog.candidate')}</span>}
                  <b data-testid="library-review-caption" title={entry.path}>{entry.name}</b>
                  {survey && (
                    <button type="button" className="library-btn" aria-label={t('libraryCompareDialog.exclude', { name: entry.name })}
                      onClick={() => onExclude(entry.path)}>×</button>
                  )}
                </figcaption>
                <LibraryReviewPreview entry={entry} />
              </figure>
            ))}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
