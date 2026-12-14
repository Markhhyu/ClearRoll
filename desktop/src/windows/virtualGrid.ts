// virtualGrid.ts — pure layout math for a CSS Grid virtual scroller.
//
// Keeps a bounded DOM window of cards while preserving exact CSS Grid row-gap
// spacing via top/bottom full-span spacer elements.

export interface VirtualGridWindowInput {
  totalCount: number;
  columns: number;
  rowHeight: number;
  gap: number;
  scrollTop: number;
  viewportHeight: number;
  overscanRows?: number;
}

export interface VirtualGridWindow {
  columns: number;
  totalRows: number;
  startRow: number;
  endRow: number;
  startIndex: number;
  endIndex: number;
  topSpacerPx: number;
  bottomSpacerPx: number;
  totalHeight: number;
}

export function computeGridColumns(innerWidth: number, minCardWidth: number, gap: number): number {
  const safeMin = Math.max(1, minCardWidth);
  const safeGap = Math.max(0, gap);
  const safeWidth = Math.max(0, innerWidth);
  return Math.max(1, Math.floor((safeWidth + safeGap) / (safeMin + safeGap)));
}

/** Match `.library-cell` geometry before first DOM measurement:
 *  padding 6px*2 + border 1px*2 = 14px box inset, 4:3 preview area, 6px gap, ~24px footer. */
export function estimateRowHeight(innerWidth: number, columns: number, gap: number, uiScale = 1): number {
  const cols = Math.max(1, columns);
  const cellWidth = Math.max(40, (Math.max(0, innerWidth) - Math.max(0, gap) * (cols - 1)) / cols);
  const thumbWidth = Math.max(20, cellWidth - 14);
  const thumbHeight = thumbWidth * 0.75 + 2;
  const footerHeight = 24 * Math.max(0.5, uiScale);
  return Math.ceil(14 + thumbHeight + 6 + footerHeight);
}

export function computeVirtualGridWindow(input: VirtualGridWindowInput): VirtualGridWindow {
  const columns = Math.max(1, Math.floor(input.columns));
  const rowHeight = Math.max(1, input.rowHeight);
  const gap = Math.max(0, input.gap);
  const overscanRows = Math.max(0, Math.floor(input.overscanRows ?? 3));
  const totalCount = Math.max(0, Math.floor(input.totalCount));
  const totalRows = totalCount === 0 ? 0 : Math.ceil(totalCount / columns);
  if (totalRows === 0) {
    return {
      columns,
      totalRows: 0,
      startRow: 0,
      endRow: 0,
      startIndex: 0,
      endIndex: 0,
      topSpacerPx: 0,
      bottomSpacerPx: 0,
      totalHeight: 0,
    };
  }

  const pitch = rowHeight + gap;
  const totalHeight = totalRows * rowHeight + (totalRows - 1) * gap;
  const scrollTop = Math.max(0, input.scrollTop);
  const viewportHeight = Math.max(rowHeight, input.viewportHeight);
  const firstVisible = Math.min(totalRows - 1, Math.floor(scrollTop / pitch));
  const lastVisible = Math.min(totalRows - 1, Math.floor((scrollTop + viewportHeight) / pitch));

  const startRow = Math.max(0, firstVisible - overscanRows);
  const endRow = Math.min(totalRows, lastVisible + 1 + overscanRows);
  const startIndex = Math.min(totalCount, startRow * columns);
  const endIndex = Math.min(totalCount, endRow * columns);

  // CSS Grid inserts `gap` after topSpacer and before bottomSpacer, so subtract
  // one `gap` from each non-zero spacer to keep totalHeight invariant.
  const topSpacerPx = startRow > 0 ? Math.max(0, startRow * pitch - gap) : 0;
  const remainingRows = totalRows - endRow;
  const bottomSpacerPx = remainingRows > 0 ? Math.max(0, remainingRows * pitch - gap) : 0;

  return {
    columns,
    totalRows,
    startRow,
    endRow,
    startIndex,
    endIndex,
    topSpacerPx,
    bottomSpacerPx,
    totalHeight,
  };
}

export function scrollTopForIndex(
  index: number,
  columns: number,
  rowHeight: number,
  gap: number,
  paddingTop: number,
  scrollTop: number,
  viewportHeight: number,
): number | null {
  if (index < 0 || columns < 1 || viewportHeight <= 0) return null;
  const row = Math.floor(index / columns);
  const rowTop = paddingTop + row * (rowHeight + gap);
  const rowBottom = rowTop + rowHeight;
  const viewTop = scrollTop;
  const viewBottom = scrollTop + viewportHeight;
  if (rowTop < viewTop) return Math.max(0, rowTop - paddingTop);
  if (rowBottom > viewBottom) return Math.max(0, rowBottom - viewportHeight + paddingTop);
  return null;
}
