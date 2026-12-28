import { expect, it } from 'vitest';
import { groupReview } from './groupReview';
import type { PhotoScopeInput } from './photoScope';

const group = ['A', 'B', 'C', 'D'];
const input: PhotoScopeInput = { group, visible: group, picked: ['A', 'B', 'D'], current: 'A', source: 'A' };
const none = new Set<string>();

it('counts the source once even when unchecked or filtered, without adding an outsider', () => {
  for (const picked of [input.picked, ['B', 'D', 'E'], ['a', 'A', 'B', 'b', 'D']]) {
    expect(groupReview({ ...input, picked, visible: ['C', 'D', 'E'] }, new Set(['C', 'B', 'E']))).toEqual({
      current: null, total: 3, done: ['B'], pending: ['D'], hiddenPending: ['A'], next: 'D',
    });
  }
});

it('keeps the display order, skipping non-members, completed and hidden photos and wrapping once', () => {
  const reordered = { ...input, visible: ['D', 'C', 'B', 'A'] };
  expect(groupReview(reordered, none)?.next).toBe('D');
  expect(groupReview({ ...reordered, current: 'D' }, none)?.next).toBe('B');
  expect(groupReview({ ...reordered, current: 'D' }, new Set(['B']))?.next).toBe('A');
  expect(groupReview({ ...reordered, current: 'C' }, new Set(['D']))).toMatchObject({ current: null, next: 'B' });
  expect(groupReview({ ...input, visible: ['A', 'C'] }, none))
    .toMatchObject({ next: null, pending: ['A'], hiddenPending: ['B', 'D'] });
  expect(groupReview(input, new Set(['A', 'B', 'D']))).toMatchObject({ next: null, pending: [], hiddenPending: [] });
});

it('does not confuse equal filenames, ambiguous group identities or missing sources', () => {
  const group = ['/left/A.jpg', '/right/A.jpg', 'B', 'b'];
  const roll = { group, visible: group, picked: group, current: group[0]!, source: group[0]! };
  expect(groupReview(roll, new Set([group[0]!]))).toMatchObject({ total: 2, next: group[1] });
  for (const source of [null, '', 'B', 'absent']) expect(groupReview({ ...roll, source }, none)).toBeNull();
});

it('steps from the actual position of an open outsider, even if it has never been in the group', () => {
  const roll = { ...input, group: ['A', 'B', 'D'], current: 'C' };
  expect(groupReview(roll, none)).toMatchObject({ current: null, next: 'D' });
  expect(groupReview(roll, new Set(['D']))?.next).toBe('A');
  expect(groupReview({ ...roll, visible: ['B', 'A', 'D'] }, none)?.next).toBe('B');
});

it('accounts for every photo in a 24-frame group after filtering a 100-frame roll', () => {
  const group = Array.from({ length: 100 }, (_, i) => 'frame-' + i);
  const picked = group.slice(0, 24);
  const visible = group.filter((_, i) => i % 2 === 0);
  const done = new Set(['frame-0', 'frame-7', 'frame-8', 'frame-99']);
  const state = groupReview({ group, visible, picked, source: 'frame-0', current: 'frame-6' }, done)!;
  expect(state).toMatchObject({ total: 24, next: 'frame-10' });
  expect(state.done).toHaveLength(3);
  expect(state.pending).toHaveLength(10);
  expect(state.hiddenPending).toHaveLength(11);
  expect([...state.done, ...state.pending, ...state.hiddenPending].sort()).toEqual([...picked].sort());
});
