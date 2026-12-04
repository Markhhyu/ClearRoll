import { describe, expect, it } from 'vitest';
import {
  computeGridColumns,
  computeVirtualGridWindow,
  estimateRowHeight,
  scrollTopForIndex,
} from './virtualGrid';

describe('virtual grid geometry', () => {
  it('computes column counts matching CSS auto-fill minmax', () => {
    expect(computeGridColumns(900, 156, 12)).toBe(5);
    expect(computeGridColumns(100, 156, 12)).toBe(1);
    expect(computeGridColumns(0, 156, 12)).toBe(1);
  });

  it('keeps total virtual height exact regardless of scroll window position', () => {
    const columns = 5;
    const rowHeight = 164;
    const gap = 12;
    const totalCount = 10_000;
    const expectedTotalHeight = 2000 * rowHeight + 1999 * gap;

    for (const scrollTop of [0, 500, 15_000, 175_000, 999_999]) {
      const win = computeVirtualGridWindow({
        totalCount,
        columns,
        rowHeight,
        gap,
        scrollTop,
        viewportHeight: 800,
        overscanRows: 3,
      });
      const visibleRows = win.endRow - win.startRow;
      const spacerGaps = (win.topSpacerPx > 0 ? gap : 0) + (win.bottomSpacerPx > 0 ? gap : 0);
      const renderedSpan =
        win.topSpacerPx +
        win.bottomSpacerPx +
        visibleRows * rowHeight +
        Math.max(0, visibleRows - 1) * gap +
        spacerGaps;

      expect(win.totalHeight).toBe(expectedTotalHeight);
      expect(renderedSpan).toBe(expectedTotalHeight);
      expect(win.endIndex - win.startIndex).toBeLessThanOrEqual(65);
      expect(win.endIndex - win.startIndex).toBeGreaterThan(0);
    }
  });

  it('handles empty grids cleanly', () => {
    const win = computeVirtualGridWindow({
      totalCount: 0,
      columns: 4,
      rowHeight: 150,
      gap: 12,
      scrollTop: 0,
      viewportHeight: 600,
    });
    expect(win.totalRows).toBe(0);
    expect(win.startIndex).toBe(0);
    expect(win.endIndex).toBe(0);
    expect(win.topSpacerPx).toBe(0);
    expect(win.bottomSpacerPx).toBe(0);
  });

  it('computes scrollTop adjustments only when target row leaves viewport', () => {
    expect(scrollTopForIndex(0, 4, 150, 12, 14, 0, 500)).toBeNull();
    expect(scrollTopForIndex(12, 4, 150, 12, 14, 0, 500)).toBe(14 + 3 * 162 + 150 - 500 + 14);
    expect(scrollTopForIndex(0, 4, 150, 12, 14, 300, 500)).toBe(0);
  });

  it('estimates sensible card height for 4:3 thumbnails', () => {
    expect(estimateRowHeight(900, 5, 12, 1)).toBeGreaterThan(150);
  });
});
