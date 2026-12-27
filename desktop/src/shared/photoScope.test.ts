import { describe, expect, it } from 'vitest';
import { adjacentPhoto, previewPhotoScope, type PhotoScopeInput } from './photoScope';

const input: PhotoScopeInput = {
  group: ['A', 'B', 'C'],
  visible: ['A', 'C'],
  picked: ['C', 'B', 'A', 'C'],
  current: 'C',
  source: 'A',
};

describe('read-only photo scope', () => {
  it('separates the focused photo, grid marks and style recipients', () => {
    expect(previewPhotoScope(input)).toEqual({
      current: 'C', visible: ['A', 'C'], singleMarks: ['C'], gridMarks: ['A', 'C'],
      hiddenPicks: ['B'], source: 'A', syncTargets: ['C'],
    });
  });

  it('keeps a filtered-out, unchecked source pinned when focus moves', () => {
    const scope = previewPhotoScope({ ...input, visible: ['C', 'B'], picked: ['C', 'B'], current: 'B' });
    expect(scope.source).toBe('A');
    expect(scope.singleMarks).toEqual(['B']);
    expect(scope.gridMarks).toEqual(['C', 'B']);
    expect(scope.syncTargets).toEqual(['B', 'C']);
    expect(adjacentPhoto(scope, -1)).toBe('C');
  });

  it('never infers a missing source or a current photo from the picks', () => {
    for (const source of [null, 'gone']) {
      const scope = previewPhotoScope({ ...input, source, current: 'B' });
      expect(scope.source).toBeNull();
      expect(scope.syncTargets).toEqual([]);
      expect(scope.singleMarks).toEqual([]);
      expect(adjacentPhoto(scope, 1)).toBeNull();
    }
  });

  it('does not require a pick to mark a single frame or invent any grid picks', () => {
    const scope = previewPhotoScope({ ...input, picked: [] });
    expect(scope.singleMarks).toEqual(['C']);
    expect(scope.gridMarks).toEqual([]);
    expect(scope.syncTargets).toEqual([]);
    expect(previewPhotoScope({ ...input, picked: ['A', 'B'] }).syncTargets).toEqual([]);
  });

  it('moves only within the filtered order, including pending steps and edges', () => {
    const scope = previewPhotoScope({ ...input, current: 'A' });
    expect(adjacentPhoto(scope, 1)).toBe('C');
    expect(adjacentPhoto(scope, -1)).toBeNull();
    expect(adjacentPhoto(scope, 1, 'C')).toBeNull();
    expect(adjacentPhoto(scope, -1, 'C')).toBe('A');
    expect(adjacentPhoto(scope, 1, 'B')).toBeNull();
    expect(adjacentPhoto(previewPhotoScope({ ...input, visible: [] }), 1)).toBeNull();
  });

  it('excludes out-of-group and ambiguous paths and resolves catalog aliases once', () => {
    const scope = previewPhotoScope({
      group: ['A', 'B', 'b', 'C', 'C'], visible: ['a', 'B', 'c', 'C', 'D'],
      picked: ['D', 'a', 'b', 'c'], current: 'b', source: 'a',
    });
    expect(scope.visible).toEqual(['A', 'C']);
    expect(scope.current).toBeNull();
    expect(scope.source).toBe('A');
    expect(scope.syncTargets).toEqual(['C']);
    expect(previewPhotoScope({ ...input, group: ['A', 'a', 'C'] }).syncTargets).toEqual([]);
  });

  it('does not silently expand an existing preview when a filter is cleared', () => {
    const visible = ['A', 'C'];
    const selection = { ...input, visible };
    const before = previewPhotoScope(selection);
    visible.splice(1, 0, 'B');
    expect(previewPhotoScope(selection).syncTargets).toEqual(['B', 'C']);
    expect(before.visible).toEqual(['A', 'C']);
    expect(before.hiddenPicks).toEqual(['B']);
    expect(before.syncTargets).toEqual(['C']);
    expect(Object.isFrozen(before.syncTargets)).toBe(true);
  });

  it('does not retarget a snapshot when the pinned source changes', () => {
    const selection = { ...input };
    const before = previewPhotoScope(selection);
    selection.source = 'C';
    expect(previewPhotoScope(selection).syncTargets).toEqual(['A']);
    expect(before.source).toBe('A');
    expect(before.syncTargets).toEqual(['C']);
  });

  it('previews exactly 23 recipients in an ordered group of 24 from 100 photos', () => {
    const all = Array.from({ length: 100 }, (_, index) => String(index + 1));
    const group = all.filter((_, index) => index % 4 === 0).slice(0, 24);
    const scope = previewPhotoScope({ group, visible: all, picked: all, current: '9', source: '1' });
    expect(scope.visible).toEqual(group);
    expect(scope.syncTargets).toHaveLength(23);
    expect(scope.syncTargets).toEqual(group.slice(1));
  });
});
