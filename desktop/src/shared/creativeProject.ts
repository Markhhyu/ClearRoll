import { availableMedia, CHANNELS, readDrafts, type Channel, type PostDraft, type PostDrafts } from './publication';
import type { Catalog, CatalogCollection } from './catalog';

export interface Shot { id: string; title: string; paths: string[] }
export interface ProjectTarget { projectId: string; shotId: string }
export interface Grade { id: string; name: string; film: string | null; paper: string | null }
export interface FinishedPhoto {
  source: string;
  path: string;
  grade: Grade;
  publishedOn?: Channel[];
  exportedAt: number;
  width: number;
  height: number;
}

export interface CreativeProject {
  brief: string;
  drafts?: PostDrafts;
  shots: Shot[];
  outputs: FinishedPhoto[];
}

export type ProjectCollection = CatalogCollection & { project: CreativeProject };

export function isProject(c: CatalogCollection): c is ProjectCollection {
  return !!c.project;
}

function row(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}
const text = (s: unknown) => typeof s === 'string' ? s : '';

/** Collection membership is authoritative. Never restore a dangling source or assign it twice. */
export function decodeProject(raw: unknown, paths: string[]): CreativeProject | undefined {
  if (!row(raw) || !Array.isArray(raw.shots)) return;
  const members = new Set(paths);
  const available = new Set(paths);
  const shots: Shot[] = [];
  const ids = new Set<string>();
  for (const s of raw.shots) {
    if (!row(s)) continue;
    const id = text(s.id);
    const title = text(s.title).trim();
    if (!id || !title || ids.has(id)) continue;
    ids.add(id);
    const assigned: string[] = [];
    if (Array.isArray(s.paths)) for (const value of s.paths) {
      const key = text(value).toLowerCase();
      if (available.delete(key)) assigned.push(key);
    }
    shots.push({ id, title, paths: assigned });
  }
  if (!shots.length) return;
  shots[0]!.paths.push(...available);
  const outputs: FinishedPhoto[] = [];
  const seen = new Set<string>();
  for (const o of Array.isArray(raw.outputs) ? raw.outputs : []) {
    if (!row(o) || !row(o.grade)) continue;
    const source = text(o.source).toLowerCase();
    const path = text(o.path);
    const id = text(o.grade.id);
    const key = source + '\0' + path.toLowerCase();
    if (!members.has(source) || !path || !id || seen.has(key)
      || typeof o.exportedAt !== 'number' || typeof o.width !== 'number' || typeof o.height !== 'number') continue;
    seen.add(key);
    const channels = o.publishedOn;
    const publishedOn = Array.isArray(channels) ? CHANNELS.filter((ch) => channels.includes(ch)) : [];
    outputs.push({ source, path, ...(publishedOn.length && { publishedOn }), exportedAt: o.exportedAt, width: o.width, height: o.height,
      grade: { id, name: text(o.grade.name), film: text(o.grade.film) || null, paper: text(o.grade.paper) || null } });
  }
  return { brief: text(raw.brief), shots, outputs, drafts: readDrafts(raw.drafts, outputs) };
}

export function changeMembers(c: CatalogCollection, paths: string[], rename?: [string, string]): CatalogCollection {
  if (!c.project) return { ...c, paths };
  const keep = new Set(paths);
  const remap = (p: string) => rename && p === rename[0] ? rename[1] : p;
  const shots = c.project.shots.map((s) => ({ ...s, paths: s.paths.map(remap).filter((p) => keep.delete(p)) }));
  shots[0]!.paths.push(...keep);
  const members = new Set(paths);
  const outputs = c.project.outputs.map((o) => ({ ...o, source: remap(o.source) })).filter((o) => members.has(o.source));
  return { ...c, paths, project: { ...c.project, shots, outputs, drafts: readDrafts(c.project.drafts, outputs) } };
}

/** A deliberate target applies only to this import / selection. Keep other projects independent. */
export function linkShot(catalog: Catalog, target: ProjectTarget, paths: readonly string[]): Catalog {
  const wanted = new Set(paths.map((p) => p.toLowerCase()));
  const keys = catalog.entries.map((e) => e.path.toLowerCase()).filter((p) => wanted.has(p));
  if (!keys.length) return catalog;
  return { ...catalog, collections: catalog.collections.map((c) => {
    if (!isProject(c) || c.id !== target.projectId || !c.project.shots.some((s) => s.id === target.shotId)) return c;
    const shots = c.project.shots.map((s) => ({ ...s, paths: s.id === target.shotId
      ? [...new Set([...s.paths, ...keys])] : s.paths.filter((p) => !wanted.has(p)) }));
    return { ...c, paths: [...new Set([...c.paths, ...keys])], project: { ...c.project, shots } };
  }) };
}

/** A path belongs to the last successful writer, even if the replacement isn't a project photo. */
export function recordOutputs(catalog: Catalog, writes: readonly FinishedPhoto[]): Catalog {
  if (!writes.length || !catalog.collections.some(isProject)) return catalog;
  // Receipts arrive in write order. Keep all source links of the last
  // physical output version (e.g. a collage), not an older receipt that
  // happens to belong to a different project.
  const newestFirst = [...writes].reverse();
  const last = new Map(availableMedia(newestFirst).map((o) => [o.path.toLowerCase(), o]));
  const freshOutputs = newestFirst.filter((o) => {
    const current = last.get(o.path.toLowerCase())!;
    return o.path === current.path && o.exportedAt === current.exportedAt;
  });
  let changed = false;
  const collections = catalog.collections.map((c) => {
    if (!isProject(c)) return c;
    const members = new Set(c.paths);
    const fresh = freshOutputs.filter((o) => members.has(o.source));
    const kept = c.project.outputs.filter((o) => !last.has(o.path.toLowerCase()));
    if (!fresh.length && kept.length === c.project.outputs.length) return c;
    changed = true;
    const outputs = [...fresh, ...kept];
    // A re-export to the same filename must not silently replace an already chosen picture.
    return { ...c, project: { ...c.project, outputs, drafts: readDrafts(c.project.drafts, outputs) } };
  });
  return changed ? { ...catalog, collections } : catalog;
}

/** Mark exact exports only. Collage rows for the same file always move together. */
export function markPublication(project: CreativeProject, files: PostDraft['media'], channel: Channel, published: boolean) {
  const requested = new Map(files.map((f) => [f.path, f.exportedAt]));
  if (!requested.size || requested.size !== files.length) return null;
  const available = new Map(availableMedia(project.outputs).map((o) => [o.path, o.exportedAt]));
  if (files.some((file) => available.get(file.path) !== file.exportedAt)) return null;
  const matched = new Set<string>();
  const outputs = project.outputs.map((output) => {
    if (requested.get(output.path) !== output.exportedAt) return output;
    matched.add(output.path);
    const updated = { ...output };
    const channels = new Set(output.publishedOn);
    if (published) channels.add(channel);
    else channels.delete(channel);
    if (channels.size) updated.publishedOn = [...channels];
    else delete updated.publishedOn;
    return updated;
  });
  return matched.size === requested.size ? { ...project, outputs } : null;
}
