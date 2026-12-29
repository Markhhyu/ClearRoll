import type { Catalog, CatalogEntry } from './catalog';

export interface Sample { id: string; tags: string[]; projects: string[] }
export type SampleChange =
  | { action: 'add' | 'remove' }
  | { action: 'tag' | 'untag'; tag: string }
  | { action: 'link' | 'unlink'; projectId: string };

export function readSample(value: unknown): Sample | undefined {
  if (!value || typeof value !== 'object') return;
  const v = value as Partial<Sample>;
  if (typeof v.id !== 'string' || !/^[a-zA-Z0-9_-]{1,96}$/.test(v.id)) return;
  const strings = (list: unknown) => Array.isArray(list)
    ? [...new Set(list.filter((s): s is string => typeof s === 'string' && !!s.trim()).map(s => s.trim()))] : [];
  return { id: v.id, tags: strings(v.tags), projects: strings(v.projects) };
}

// Tags are already case-insensitive for add/remove; readers and controls
// must use the same key while keeping the user's stored display spelling.
export const sampleTagKey = (tag: string) => tag.trim().toLowerCase();
export const hasSampleTag = (tags: readonly string[], tag: string) =>
  tags.some(value => sampleTagKey(value) === sampleTagKey(tag));

export function uniqueSampleTags(tags: readonly string[]) {
  const byKey = new Map<string, string>();
  for (const tag of tags) if (!byKey.has(sampleTagKey(tag))) byKey.set(sampleTagKey(tag), tag);
  return [...byKey.values()];
}

export function updateSamples(catalog: Catalog, paths: readonly string[], change: SampleChange): Catalog {
  const keys = new Set(paths);
  if (!keys.size || catalog.entries.filter(e => keys.has(e.path)).length !== keys.size) throw new Error('Invalid selection');
  if ('projectId' in change && !catalog.collections.some(c => c.id === change.projectId && c.project)) throw new Error('Unknown project');
  if ('tag' in change && (!change.tag.trim() || change.tag.trim() === '*' || change.tag.trim().length > 64 || /[\r\n]/.test(change.tag))) throw new Error('Invalid tag');
  const entries = catalog.entries.map(e => {
    if (!keys.has(e.path)) return e;
    if (change.action === 'remove') {
      const copy = { ...e };
      delete copy.sample;
      return copy;
    }
    if (!e.sample && (change.action === 'untag' || change.action === 'unlink')) return e;
    const sample: Sample = e.sample ? { ...e.sample } : { id: crypto.randomUUID(), tags: [], projects: [] };
    if ('tag' in change) {
      const tag = change.tag.trim();
      const other = sample.tags.filter(x => sampleTagKey(x) !== sampleTagKey(tag));
      sample.tags = change.action === 'untag' ? other : other.length === sample.tags.length ? [...other, tag] : sample.tags;
    }
    if ('projectId' in change) {
      sample.projects = change.action === 'link' ? [...new Set([...sample.projects, change.projectId])]
        : sample.projects.filter(p => p !== change.projectId);
    }
    return { ...e, sample };
  });
  return { ...catalog, entries };
}

export function findSamples(entries: CatalogEntry[], tag = '', projectId = '', query = '') {
  const q = query.trim().toLowerCase();
  const key = sampleTagKey(tag);
  return entries.filter(e => e.sample && (!key || (key === '*' ? !e.sample.tags.length : hasSampleTag(e.sample.tags, key)))
    && (!projectId || e.sample.projects.includes(projectId))
    && (!q || [e.name, e.title, e.caption, ...e.sample.tags].some(s => s.toLowerCase().includes(q))));
}
