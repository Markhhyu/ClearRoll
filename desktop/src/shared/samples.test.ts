import { describe, expect, it } from 'vitest';
import { decodeCatalog, deleteCollection, encodeCatalog } from './catalog';
import { isProject } from './creativeProject';
import { findSamples, updateSamples } from './samples';
import { exportPlan, parsePlan, PLAN_LIMIT } from './planMarkdown';

const paths = ['/private/001.jpg', '/private/002.jpg'];
function fixture() {
  return decodeCatalog({
    entries: paths.map(path => ({ path, rating: 4, keywords: ['keep'] })),
    collections: ['p1', 'p2'].map(id => ({
      name: '海边', id, paths: [], project: { brief: '## 服装\n**白裙**', shots: [{ id: 's', title: '逆光', paths: [] }] },
    })),
  }, 1);
}
describe('sample library', () => {
  it('keeps multiple labels and projects independent of source assignments across reloads', () => {
    let c = fixture();
    for (const tag of ['窗边', 'Light', 'light']) c = updateSamples(c, paths, { action: 'tag', tag });
    for (const projectId of ['p1', 'p2']) c = updateSamples(c, paths, { action: 'link', projectId });
    c = decodeCatalog(JSON.parse(JSON.stringify(encodeCatalog(c))));
    expect(findSamples(c.entries, '窗边', 'p2', '001')).toHaveLength(1);
    expect(c.entries[0]!.sample?.tags).toEqual(['窗边', 'Light']);
    expect(c.collections[0]?.paths).toEqual([]);
    c = deleteCollection(c, 'p1');
    expect(c.entries[0]!.sample?.projects).toEqual(['p2']);
    c = updateSamples(c, paths, { action: 'unlink', projectId: 'p2' });
    expect(findSamples(c.entries)).toHaveLength(2);
    c = updateSamples(c, paths, { action: 'remove' });
    expect(c.entries).toEqual(fixture().entries);
  });
  it('rejects an unknown path or target without partial tags', () => {
    const c = fixture();
    expect(() => updateSamples(c, [...paths, 'unknown'], { action: 'add' })).toThrow();
    expect(() => updateSamples(c, paths, { action: 'link', projectId: 'gone' })).toThrow();
    expect(() => updateSamples(c, paths, { action: 'tag', tag: '*' })).toThrow();
    expect(findSamples(c.entries)).toHaveLength(0);
  });
});
describe('plan interchange', () => {
  it('exports only sample names, labels and opaque IDs, restoring known references', () => {
    const c = updateSamples(fixture(), paths, { action: 'link', projectId: 'p1' });
    const md = exportPlan(c.collections.find(isProject)!, c.entries, ['拍摄清单', '参考样片']);
    expect(md).not.toContain('/private');
    expect(parsePlan(md, '', c.entries)).toEqual({
      name: '海边', brief: '## 服装\n**白裙**', shots: ['逆光'], references: paths,
    });
    const other = parsePlan(md, '');
    expect(other.references).toEqual([]);
    expect(other.brief).toContain('001.jpg');
  });
  it('recognizes external lists and ignores fenced examples', () => {
    const code = '~~~\n## Shots\n- Test\n~~~';
    const d = parsePlan('\ufeff' + code + '\r\n## Shot list\r\n1. Lens\r\n- [ ] 沙滩\n## Next\nNotes', 'trip.md');
    expect(d).toEqual({ name: 'trip', brief: code + '\n## Next\nNotes', shots: ['Lens', '[ ] 沙滩'], references: [] });
  });
  it('rejects empty, binary and oversized plans', () => {
    for (const value of [' ', 'a\0', 'x'.repeat(PLAN_LIMIT + 1)]) expect(() => parsePlan(value, '')).toThrow();
  });
});

it('finds one tag identity across case variants without changing the stored display spelling', () => {
  let c = fixture();
  c = updateSamples(c, [paths[0]!], { action: 'tag', tag: 'PortraitLight' });
  c = updateSamples(c, [paths[1]!], { action: 'tag', tag: 'portraitlight' });
  expect(findSamples(c.entries, ' PORTRAITLIGHT ')).toHaveLength(2);
  expect(findSamples(c.entries, 'portraitlight').map(e => e.sample!.tags)).toEqual([
    ['PortraitLight'], ['portraitlight'],
  ]);
  expect(findSamples(c.entries, '*')).toHaveLength(0);
});
