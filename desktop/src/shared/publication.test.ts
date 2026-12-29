import { expect, it } from 'vitest';
import { availableMedia, moveMedia, postText, readDrafts, type PostDraft } from './publication';

const a = { path: 'd:/a.jpg', exportedAt: 100 };
const b = { path: 'd:/b.jpg', exportedAt: 200 };
const draft: PostDraft = { title: 'Afternoon', body: 'Window light', tags: '#test', detail: 'Private note',
  activity: '#event', music: '106 BPM', mood: 'quiet', media: [a, b] };

it('only copies public fields, leaving out local paths and prompt text', () => {
  expect(postText(draft)).toBe('Afternoon\n\nWindow light\n\n#test #event');
  expect(postText({ ...draft, title: '', activity: '', tags: '' })).toBe('Window light');
});

it('orders a single collage once and preserves the cover per channel', () => {
  expect(availableMedia([a, b, a])).toEqual([a, b]);
  expect(moveMedia(draft.media, 1, 0)).toEqual([b, a]);
  expect(moveMedia(draft.media, 0, -1)).toBe(draft.media);
  const saved = readDrafts({ douyin: draft, wechat: { ...draft, media: [b, a] } }, [a, b]);
  expect(saved.douyin).toEqual(draft);
  expect(saved.wechat?.media).toEqual([b, a]);
});

it('does not silently use replacement exports, orphan paths, unknown platforms or malformed values', () => {
  expect(readDrafts({ other: draft, douyin: { ...draft, mood: 123, media: [a, a, null, b] } }, [a, { ...b, exportedAt: 201 }]))
    .toEqual({ douyin: { ...draft, mood: 'light', media: [a] } });
  expect(readDrafts({ rednote: draft }, []).rednote?.media).toEqual([]);
});

it('uses the same current output identity as the media picker when older rows share a filename', () => {
  const replacement = { ...a, exportedAt: 101 };
  const outputs = [replacement, b, a];
  expect(availableMedia(outputs)).toEqual([replacement, b]);
  expect(readDrafts({ douyin: draft, rednote: { ...draft, media: [replacement] } }, outputs))
    .toMatchObject({ douyin: { media: [b] }, rednote: { media: [replacement] } });
});
