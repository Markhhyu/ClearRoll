import { describe, expect, it } from 'vitest';
import { addImportedFiles, decodeCatalog, emptyCatalog, encodeCatalog, removeEntries, renameEntry, setCollectionMembership } from './catalog';
import { linkShot, markPublication, recordOutputs, type FinishedPhoto } from './creativeProject';

const source = 'd:/a.arw';
const output: FinishedPhoto = { path: 'D:/A-2.jpg', source, exportedAt: 10, width: 1200, height: 800,
  grade: { id: 'v1', name: '50D', film: 'vision', paper: null } };
function fixture() {
  const { catalog } = addImportedFiles(emptyCatalog(), 'D:/', ['A.ARW', 'B.ARW'].map((name) => ({
    path: 'D:/' + name, name, size: 10, mtime_ms: 123,
  })));
  catalog.collections = ['one', 'two'].map((id) => ({ name: id, id, paths: [], createdAt: 1,
    project: { brief: 'Story', shots: [{ id: 'a', title: 'Portrait', paths: [] }], outputs: [] } }));
  const one = linkShot(catalog, { projectId: 'one', shotId: 'a' }, ['D:/A.ARW', source, 'D:/b.arw', 'missing']);
  return linkShot(one, { projectId: 'two', shotId: 'a' }, [source]);
}

describe('creative project catalog links', () => {
  it('keeps suffixes and many-to-many collage links across a restart', () => {
    const collage = { ...output, path: 'D:/collage.jpg' };
    const written = recordOutputs(fixture(), [output, collage, { ...collage, source: 'd:/b.arw' }]);
    const restored = decodeCatalog(encodeCatalog(written));
    expect(restored.collections.map((c) => c.project!.outputs.length)).toEqual([3, 2]);
    expect(restored.collections[0]!.project!.outputs[2]).toEqual(output);
    const replaced = recordOutputs(restored, [{ ...output, path: 'd:/A-2.jpg', source: 'd:/b.arw' }]);
    expect(replaced.collections.map((c) => c.project!.outputs.length)).toEqual([3, 2]); // Other projects retain their own historical receipt.
    expect(recordOutputs(replaced, [{ ...output, source: 'd:/other.arw' }]).collections[0]!.project!.outputs).toHaveLength(3);
  });

  it('follows file renames and unlinks only the selected membership', () => {
    const catalog = renameEntry(recordOutputs(fixture(), [output]), 'D:/A.ARW', 'D:/Moved.ARW');
    expect(catalog.collections[0]!.project!.outputs[0]?.source).toBe('d:/moved.arw');
    const removed = setCollectionMembership(catalog, 'one', ['D:/Moved.ARW'], false);
    expect(removed.collections.map((c) => c.project!.outputs.length)).toEqual([0, 1]);
    const deleted = removeEntries(removed, ['d:/moved.arw']);
    expect(deleted.collections[1]!.project!.shots[0]!.paths).toEqual([]);
    expect(deleted.collections[1]!.project!.outputs).toEqual([]);
  });

  it('ignores corrupt metadata, repeated links, and dangling files', () => {
    const catalog = fixture();
    const c = catalog.collections[0]!;
    c.paths.push('missing');
    c.project!.shots.push({ id: 'a', title: 'Repeated', paths: [source] });
    c.project!.outputs = [output, output, { ...output, source: 'missing', path: 'old.jpg' }];
    const restored = decodeCatalog(encodeCatalog(catalog));
    expect(restored.collections[0]!.paths).toHaveLength(2);
    expect(restored.collections[0]!.project!.shots).toHaveLength(1);
    expect(restored.collections[0]!.project!.outputs).toEqual([output]);
    expect(recordOutputs(catalog, [])).toBe(catalog);
  });
});

it('archives alias rows with their publication and draft links instead of dropping them during decode', () => {
  const catalog = fixture();
  const project = catalog.collections[0]!.project!;
  project.outputs = [{ ...output, path: 'D:/./A-2.jpg', exportedAt: 11 },
    { ...output, publishedOn: ['rednote'] }];
  project.drafts = { rednote: { media: [output], title: 'before', body: '', activity: '', tags: '', detail: '', mood: 'fun' } };
  const c = decodeCatalog(encodeCatalog(decodeCatalog(encodeCatalog(catalog)))).collections[0]!.project!;
  expect(c.outputs).toHaveLength(1);
  expect(c.drafts?.rednote).toMatchObject({ media: [], title: 'before' });
  expect(c.outputHistory).toEqual([{ ...output, publishedOn: ['rednote'], draftChannels: ['rednote'] }]);
});

it('keeps publication by platform and version across reloads, independently of editable drafts', () => {
  const catalog = recordOutputs(fixture(), [output, { ...output, source: 'd:/b.arw' }]);
  const first = catalog.collections[0]!;
  const red = markPublication(first.project!, [output], 'rednote', true)!;
  const both = markPublication(red, [output], 'douyin', true)!;
  expect(markPublication(red, [output, { ...output, path: 'other' }], 'douyin', true)).toBeNull();
  expect(markPublication(red, [{ ...output, exportedAt: 9 }], 'douyin', true)).toBeNull();
  expect(markPublication(both, [output], 'douyin', true)).toEqual(both);
  first.project = both;
  const restored = decodeCatalog(encodeCatalog(catalog)).collections[0]!.project!;
  expect(restored.outputs.map((o) => o.publishedOn)).toEqual([['rednote', 'douyin'], ['rednote', 'douyin']]);
  const single = markPublication(restored, [output], 'rednote', false)!;
  expect(single.outputs[0]!.publishedOn).toEqual(['douyin']);
  expect(markPublication(single, [output], 'douyin', false)!.outputs[0]!.publishedOn).toBeUndefined();
  const replaced = recordOutputs(catalog, [{ ...output, exportedAt: 11 }]);
  expect(replaced.collections[0]!.project!.outputs[0]!.publishedOn).toBeUndefined();
});

it('records only the final successful output version per path across project memberships', () => {
  const replacement = { ...output, exportedAt: 11, source: 'd:/b.arw' };
  const catalog = recordOutputs(fixture(), [output, replacement]);
  expect(catalog.collections[0]!.project!.outputs).toEqual([replacement]);
  expect(catalog.collections[1]!.project!.outputs).toEqual([]);
  expect(decodeCatalog(encodeCatalog(catalog)).collections[0]!.project!.outputs).toEqual([replacement]);

  // A later replacement outside both projects must not leave the earlier
  // project's receipt pointing to someone else's output.
  const unrelated = { ...replacement, source: 'd:/other.arw' };
  const replaced = recordOutputs(fixture(), [output, unrelated]);
  expect(replaced.collections.every(c => !c.project!.outputs.length)).toBe(true);

  // Several source links from the same successful collage are still valid.
  const collage = recordOutputs(fixture(), [output,
    { ...replacement, source }, replacement]);
  expect(collage.collections[0]!.project!.outputs).toEqual([replacement, { ...replacement, source }]);
  expect(collage.collections[1]!.project!.outputs).toEqual([{ ...replacement, source }]);
});

it('does not accept a stale publication marker when legacy receipts share an output path', () => {
  const project = fixture().collections[0]!.project!;
  const replacement = { ...output, source: 'd:/b.arw', exportedAt: 11 };
  project.outputs = [replacement, output];
  expect(markPublication(project, [output], 'rednote', true)).toBeNull();
  expect(markPublication(project, [replacement], 'rednote', true)?.outputs).toEqual([
    { ...replacement, publishedOn: ['rednote'] }, output,
  ]);
  expect(project.outputs).toEqual([replacement, output]);
});

it('retains A once and never rebinds its marks to B on an equal-time alias, including a replay', () => {
  const a = { ...output, contentSha256: 'a'.repeat(64) };
  const b = { ...a, path: 'd:\\a-2.jpg', contentSha256: 'b'.repeat(64) };
  const saved = recordOutputs(fixture(), [a]);
  const c = saved.collections[0]!;
  c.project = markPublication(c.project!, [a], 'rednote', true)!;
  c.project.drafts = { rednote: { title: 'Caption', media: [a], tags: '', body: '', mood: 'fun', detail: '', activity: '' } };
  const next = recordOutputs(saved, [b]);
  const again = recordOutputs(next, [b]);
  expect(again).toBe(next);
  const current = decodeCatalog(encodeCatalog(again)).collections[0]!.project!;
  expect(current.outputs).toEqual([{ ...b, exportedAt: 11 }]);
  expect(current.outputHistory).toEqual([{ ...a, draftChannels: ['rednote'], publishedOn: ['rednote'] }]);
  expect(current.drafts?.rednote).toMatchObject({ title: 'Caption', media: [] });
  expect(markPublication(current, [a], 'douyin', true)).toBeNull();
});

it('keeps distinct case-sensitive filenames separate', () => {
  const names = ['/out/File.jpg', '/out/file.jpg'];
  const next = recordOutputs(fixture(), names.map(path => ({ ...output, path })));
  expect(next.collections[0]!.project!.outputs.map(o => o.path)).toEqual([...names].reverse());
});
