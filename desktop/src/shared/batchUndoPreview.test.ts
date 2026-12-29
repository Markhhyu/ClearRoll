import { describe, expect, it } from 'vitest';
import { previewBatchUndo, previewInterruptedBatch, type BatchUndoInput } from './batchUndoPreview.ts';

function target(photoId: string) {
  return { photoId, activeVariantId: 'print', beforeGeneration: photoId + '-before' };
}

function written(photoId: string) {
  return {
    ...target(photoId), batchId: 'second', outcome: 'written', afterGeneration: photoId + '-after',
    restorePointGeneration: photoId + '-before', undo: 'not-started',
  } as const;
}

function current(photoId: string) {
  return { photoId, activeVariantId: 'print', generation: photoId + '-after', editor: 'clear' } as const;
}

function batch(...ids: string[]): BatchUndoInput {
  return {
    batchId: 'second', sourceId: '1', targets: ids.map(target), nowMs: 99,
    history: { expiresAtMs: 100, receipts: ids.map(written) }, current: ids.map(current),
  };
}

describe('conditional batch undo preview', () => {
  it('uses all 23 frozen targets in order, independently of the current view or receipt order', () => {
    const ids = Array.from({ length: 23 }, (_, i) => String(i + 2));
    const input = batch(...ids);
    const preview = previewBatchUndo({
      ...input, current: [current('1'), ...ids.map(current).reverse()],
      history: { expiresAtMs: 100, receipts: ids.map(written).reverse() },
    });
    expect(preview.invalidScope).toBe(false);
    expect(preview.rows.map(row => row.photoId)).toEqual(ids);
    expect(preview.undo.candidate).toBe(23);
    expect(preview.rows[6]).toEqual({
      photoId: '8', outcome: 'written', status: 'candidate', reason: 'unchanged-since-write',
    });
  });

  it('separates partial writes and cancellation from an unacknowledged attempt', () => {
    const results = ['unchanged', 'skipped', 'conflict', 'failed', 'not-started', 'unknown'] as const;
    const input = batch('ok', ...results, 'missing');
    const preview = previewBatchUndo({
      ...input, history: { expiresAtMs: 100, receipts: [
        ...results.map(outcome => ({ ...target(outcome), batchId: 'second', outcome })), written('ok'),
      ] },
    });
    expect(preview.writes).toEqual({
      written: 1, unchanged: 1, skipped: 1, conflict: 1, failed: 1, 'not-started': 1, unknown: 2,
    });
    expect(preview.undo).toEqual({ candidate: 1, preserve: 0, excluded: 5, restored: 0, review: 2 });
    expect(preview.rows.map(row => row.reason)).toEqual([
      'unchanged-since-write', ...results.slice(0, 5), 'uncertain-write', 'uncertain-write',
    ]);
  });

  it('does not replay a completed or interrupted restore even when the observed generation still matches', () => {
    const states = ['restored', 'unknown', 'failed', 'not-started'] as const;
    const preview = previewBatchUndo({
      ...batch(...states), history: {
        expiresAtMs: 100, receipts: states.map(undo => ({ ...written(undo), undo })),
      },
    });
    expect(preview.writes.written).toBe(4);
    expect(preview.rows.map(row => row.reason)).toEqual([
      'already-restored', 'uncertain-undo', 'uncertain-undo', 'unchanged-since-write',
    ]);
    expect(preview.undo).toEqual({ restored: 1, review: 2, candidate: 1, preserve: 0, excluded: 0 });
  });

  it('preserves a later edit, an ABA commit, an active variant switch and an editor takeover', () => {
    const input = batch('3', '5', '8', '9', '10');
    const preview = previewBatchUndo({ ...input, current: [
      { ...current('3'), generation: 'changed-exposure' },
      { ...current('5'), generation: 'same-content-new-commit' },
      { ...current('8'), activeVariantId: 'sibling' },
      { ...current('9'), editor: 'taken-over' },
      current('10'),
    ] });
    expect(preview.rows.map(row => row.reason)).toEqual([
      'later-edit', 'later-edit', 'variant-changed', 'editor-takeover', 'unchanged-since-write',
    ]);
    expect(preview.writes.written).toBe(5);
    expect(preview.undo.preserve).toBe(4);
    expect(preview.undo.candidate).toBe(1);
  });

  it('requires one fresh observation with proven identity and editor ownership', () => {
    const preview = previewBatchUndo({ ...batch('a', 'b', 'c', 'd', 'e'), current: [
      { ...current('a'), photoId: 'replacement' }, current('b'), current('b'),
      { ...current('c'), generation: null }, { ...current('d'), editor: 'unknown' },
      { ...current('e'), activeVariantId: '' },
    ] });
    expect(preview.undo.review).toBe(5);
    expect(preview.rows.map(row => row.reason)).toEqual(Array(5).fill('uncertain-current'));
  });

  it('cannot turn a first write into deletion or restore a missing or unrelated preimage', () => {
    const input = batch('new', 'missing', 'wrong');
    const preview = previewBatchUndo({
      ...input, targets: [{ ...target('new'), beforeGeneration: null }, target('missing'), target('wrong')],
      history: { expiresAtMs: 100, receipts: [
        { ...written('new'), beforeGeneration: null, restorePointGeneration: null },
        { ...written('missing'), restorePointGeneration: null },
        { ...written('wrong'), restorePointGeneration: 'other-before' },
      ] },
    });
    expect(preview.writes.written).toBe(3);
    expect(preview.rows.map(row => row.reason)).toEqual(['first-sidecar', 'missing-preimage', 'missing-preimage']);
    expect(preview.undo.candidate).toBe(0);
  });

  it('rejects a restored claim for a first write or a mismatched preimage', () => {
    const input = batch('new', 'wrong');
    const result = previewBatchUndo({ ...input, targets: [
      { ...target('new'), beforeGeneration: null }, target('wrong'),
    ], history: { expiresAtMs: 100, receipts: [
      { ...written('new'), beforeGeneration: null, restorePointGeneration: null, undo: 'restored' },
      { ...written('wrong'), restorePointGeneration: 'wrong-copy', undo: 'restored' },
    ] } });
    expect(result.writes.written).toBe(2);
    expect(result.undo).toMatchObject({ restored: 0, review: 2, candidate: 0 });
  });

  it('isolates duplicated, stale and inconsistent write evidence without losing the good row', () => {
    const preview = previewBatchUndo({
      ...batch('a', 'b', 'c', 'd', 'e', 'f', 'g'), history: { expiresAtMs: 100, receipts: [
        written('a'), written('a'), { ...written('b'), batchId: 'first' },
        { ...written('c'), activeVariantId: 'sibling' }, { ...written('d'), beforeGeneration: 'stale' },
        { ...written('e'), afterGeneration: 'e-before' }, { ...written('f'), afterGeneration: ' ' },
        written('g'),
      ] },
    });
    expect(preview.writes.unknown).toBe(6);
    expect(preview.rows.map(row => row.status)).toEqual([...Array(6).fill('review'), 'candidate']);
  });

  it('does not trust missing history or an expired or invalid lifetime', () => {
    const input = batch('2');
    expect(previewBatchUndo({ ...input, history: null }).rows[0]?.reason).toBe('no-history');
    for (const nowMs of [100, 101, NaN, -1]) {
      expect(previewBatchUndo({ ...input, nowMs }).rows[0]?.reason).toBe('expired');
    }
    for (const expiresAtMs of [Infinity, NaN]) {
      const history = { expiresAtMs, receipts: [written('2')] };
      expect(previewBatchUndo({ ...input, history }).rows[0]?.reason).toBe('expired');
    }
  });

  it('rejects a source, a duplicate or an out-of-scope receipt even for an empty manifest', () => {
    const history = { expiresAtMs: 100, receipts: [written('1'), written('2')] };
    for (const input of [
      batch('1', '2'), batch('2', '2'), batch(''), { ...batch('2'), batchId: ' ' },
      { ...batch('2'), history }, { ...batch(), history },
    ]) {
      expect(previewBatchUndo(input)).toMatchObject({ invalidScope: true, rows: [], undo: { candidate: 0 } });
    }
    expect(previewBatchUndo(batch())).toMatchObject({ invalidScope: false, rows: [], undo: { candidate: 0 } });
  });
});

describe('read-only recovery after interruption', () => {
  function facts(id: string) {
    const key = { ...target(id), batchId: 'second' };
    const from = id + '-after';
    return [
      { ...key, kind: 'dispatch' },
      { ...key, kind: 'commit', generation: from, preimage: key.beforeGeneration },
      { ...key, kind: 'undo-dispatch', from },
      { ...key, kind: 'restored', from, generation: id + '-restored' },
    ] as const;
  }

  it('accounts for each cut in a 23-target run, including a missing write or restore receipt', () => {
    const ids = Array.from({ length: 23 }, (_, i) => String(i + 2));
    for (let cut = 0; cut <= 4; cut++) {
      const events = ids.flatMap(id => facts(id).slice(0, id === '8' ? cut : 2));
      const result = previewInterruptedBatch({ ...batch(...ids), journal: { expiresAtMs: 100, events } });
      expect(result.rows[6]!.status).toBe(['review', 'review', 'candidate', 'review', 'restored'][cut]);
      expect(result.undo.candidate).toBe(cut === 2 ? 23 : 22);
      expect(result.writes.unknown).toBe(cut < 2 ? 1 : 0);
    }
  });

  it('distinguishes explicit cancellation, conflicts, failures and post-commit edits', () => {
    const input = batch('a', 'b', 'c', 'd', 'e');
    const result = previewInterruptedBatch({ ...input, current: [
      { ...current('d'), generation: 'changed' }, { ...current('e'), editor: 'taken-over' },
    ], journal: { expiresAtMs: 100, events: [
      { ...facts('a')[0], kind: 'not-started' }, facts('b')[0], facts('c')[0],
      { ...facts('c')[0], kind: 'failed' }, { ...facts('b')[0], kind: 'conflict' },
      ...facts('d').slice(0, 2), ...facts('e').slice(0, 2),
    ] } });
    expect(result.rows.map(row => row.reason)).toEqual(['not-started', 'conflict', 'failed', 'later-edit', 'editor-takeover']);
  });

  it('keeps a verified write when only the same-batch undo identifies the wrong version or preimage', () => {
    const [start, commit, undo, restored] = facts('a');
    for (const events of [
      [start, commit, { ...undo, activeVariantId: 'other' }, restored],
      [start, commit, undo, { ...restored, beforeGeneration: 'stale' }],
    ]) {
      const result = previewInterruptedBatch({ ...batch('a'), journal: { expiresAtMs: 100, events } });
      expect(result.rows[0]).toMatchObject({ outcome: 'written', status: 'review', reason: 'uncertain-undo' });
    }
  });

  it('distinguishes an explicit stop from a crash with no evidence about the tail of the batch', () => {
    const ids = Array.from({ length: 23 }, (_, i) => String(i + 2));
    const input = batch(...ids);
    const confirmed = [
      ...facts('2').slice(0, 2), { ...facts('3')[0], kind: 'skipped' } as const,
      ...facts('4').slice(0, 2), ...facts('5').slice(0, 2), facts('6')[0],
    ];
    const currentRows = [current('2'), { ...current('4'), generation: 'later' },
      { ...current('5'), editor: 'taken-over' as const }, current('6')];
    for (const cancelled of [true, false]) {
      const tail = cancelled ? ids.slice(5).map(id => ({ ...facts(id)[0], kind: 'not-started' as const })) : [];
      const result = previewInterruptedBatch({ ...input, current: currentRows,
        journal: { expiresAtMs: 100, events: [...confirmed, ...tail] } });
      expect(result.writes).toEqual({ written: 3, skipped: 1, failed: 0, unchanged: 0, conflict: 0,
        'not-started': cancelled ? 18 : 0, unknown: cancelled ? 1 : 19 });
      expect(result.rows.slice(0, 5).map(row => row.reason)).toEqual([
        'unchanged-since-write', 'skipped', 'later-edit', 'editor-takeover', 'uncertain-write',
      ]);
      expect(result.undo.candidate).toBe(1);
    }
  });

  it('never promotes a wrong batch, missing intent, stale undo, duplicate or expired record', () => {
    const [start, commit, undo, restored] = facts('a');
    const input = batch('a');
    for (const events of [[commit], [start, start, commit], [start, commit, commit],
      [start, { ...commit, batchId: 'other' }], [start, commit, undo, { ...restored, from: 'wrong' }],
      [start, commit, restored], [start, commit, undo, restored, restored]]) {
      const result = previewInterruptedBatch({ ...input, journal: { expiresAtMs: 100, events } });
      expect(result.rows[0]?.status).toBe('review');
    }
    expect(previewInterruptedBatch({ ...input, journal: null }).undo.review).toBe(1);
    expect(previewInterruptedBatch({ ...input, journal: { expiresAtMs: 99, events: [start, commit] } }).undo.review).toBe(1);
    expect(previewInterruptedBatch({ ...input, journal: { expiresAtMs: 100, events: facts('b') } }).invalidScope).toBe(true);
  });
});
