import { hasDigest, pathKey, sameReceipt } from './outputIdentity';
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
  contentSha256?: string;
  exportedAt: number;
  width: number;
  height: number;
}

type HistoricalOutput = FinishedPhoto & { draftChannels?: Channel[] };

export interface CreativeProject {
  brief: string;
  drafts?: PostDrafts;
  shots: Shot[];
  outputs: FinishedPhoto[];
  outputHistory?: HistoricalOutput[];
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
  const receipts = decodeOutputs(raw.outputs, members);
  const eligible = new Map(availableMedia(receipts).map(o => [pathKey(o.path), o]));
  const outputs: FinishedPhoto[] = [];
  const outputHistory: HistoricalOutput[] = [];
  for (const o of receipts) {
    if (sameReceipt(o, eligible.get(pathKey(o.path)))) outputs.push(o);
    else outputHistory.push(archive(o, readDrafts(raw.drafts, [o])));
  }
  outputHistory.push(...decodeOutputs(raw.outputHistory, members, true));
  return { brief: text(raw.brief), shots, outputs, drafts: readDrafts(raw.drafts, outputs),
    ...(outputHistory.length && { outputHistory }) };
}

function decodeOutputs(records: unknown, members: Set<string>, history = false) {
  const outputs: HistoricalOutput[] = [];
  const seen = new Set<string>();
  for (const o of Array.isArray(records) ? records : []) {
    if (!row(o) || !row(o.grade)) continue;
    const source = text(o.source).toLowerCase();
    const path = text(o.path);
    const id = text(o.grade.id);
    const key = JSON.stringify([source, path, o.exportedAt, o.contentSha256]);
    if (!members.has(source) || !path || !id || (!history && seen.has(key))
      || typeof o.exportedAt !== 'number' || typeof o.width !== 'number' || typeof o.height !== 'number') continue;
    seen.add(key);
    const channels = o.publishedOn;
    const publishedOn = Array.isArray(channels) ? CHANNELS.filter((ch) => channels.includes(ch)) : [];
    const draftChannels = o.draftChannels;
    outputs.push({ source, path,
      ...(hasDigest(o.contentSha256) && { contentSha256: o.contentSha256 }),
      ...(history && Array.isArray(draftChannels) && { draftChannels: CHANNELS.filter(ch => draftChannels.includes(ch)) }),
      ...(publishedOn.length && { publishedOn }), exportedAt: o.exportedAt, width: o.width, height: o.height,
      grade: { id, name: text(o.grade.name), film: text(o.grade.film) || null, paper: text(o.grade.paper) || null } });
  }
  return outputs;
}

export function changeMembers(c: CatalogCollection, paths: string[], rename?: [string, string]): CatalogCollection {
  if (!c.project) return { ...c, paths };
  const keep = new Set(paths);
  const remap = (p: string) => rename && p === rename[0] ? rename[1] : p;
  const shots = c.project.shots.map((s) => ({ ...s, paths: s.paths.map(remap).filter((p) => keep.delete(p)) }));
  shots[0]!.paths.push(...keep);
  const members = new Set(paths);
  const outputs = c.project.outputs.map((o) => ({ ...o, source: remap(o.source) })).filter((o) => members.has(o.source));
  const outputHistory = c.project.outputHistory?.map(o => ({ ...o, source: remap(o.source) })).filter(o => members.has(o.source));
  return { ...c, paths, project: { ...c.project, shots, outputs, ...(outputHistory && { outputHistory }), drafts: readDrafts(c.project.drafts, outputs) } };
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

function archive(o: FinishedPhoto, drafts?: PostDrafts): HistoricalOutput {
  const draftChannels = CHANNELS.filter(ch => drafts?.[ch]?.media.some(
    m => m.path === o.path && m.exportedAt === o.exportedAt));
  return { ...o, ...(draftChannels.length && { draftChannels }) };
}

/** Keep the last write per location (all links of a collage). A registration
 * never makes an earlier publication refer to a different export. */
export function recordOutputs(catalog: Catalog, writes: readonly FinishedPhoto[]): Catalog {
  if (!writes.length || !catalog.collections.some(isProject)) return catalog;
  const groups = new Map<string, FinishedPhoto[]>();
  for (const output of [...writes].reverse()) {
    const key = pathKey(output.path);
    const latest = groups.get(key);
    if (!latest) groups.set(key, [output]);
    else if (sameReceipt(output, latest[0])) latest.push(output);
  }
  let changed = false;
  const collections = catalog.collections.map(c => {
    if (!isProject(c)) return c;
    const members = new Set(c.paths);
    const previous = new Map<string, FinishedPhoto[]>();
    for (const o of c.project.outputs) {
      const key = pathKey(o.path);
      const rows = previous.get(key);
      if (rows) rows.push(o);
      else previous.set(key, [o]);
    }
    const fresh: FinishedPhoto[] = [], archived: HistoricalOutput[] = [];
    const replaced = new Set<string>();
    for (const [key, group] of groups) {
      const linked = group.filter(o => members.has(o.source));
      if (!linked.length) continue;
      const prior = previous.get(key) ?? [];
      // Replaying a complete receipt must not reset an existing publication.
      if (prior.length === linked.length && linked.every(o => hasDigest(o.contentSha256) &&
        prior.some(p => p.source === o.source && p.path === o.path && p.contentSha256 === o.contentSha256 &&
          p.width === o.width && p.height === o.height && p.grade.id === o.grade.id && p.grade.name === o.grade.name && p.grade.film === o.grade.film &&
          p.grade.paper === o.grade.paper))) continue;
      // Keep legacy draft references unambiguous even for two writes in one millisecond.
      const exportedAt = prior.reduce((t, o) => Math.max(t, o.exportedAt + 1), linked[0]!.exportedAt);
      fresh.push(...linked.map(o => ({ ...o, exportedAt })));
      for (const o of prior) archived.push(archive(o, c.project.drafts));
      replaced.add(key);
    }
    if (!fresh.length) return c;
    changed = true;
    const outputs = [...fresh, ...c.project.outputs.filter(o => !replaced.has(pathKey(o.path)))];
    return { ...c, project: { ...c.project, outputs, drafts: readDrafts(c.project.drafts, outputs),
      ...(archived.length && { outputHistory: [...archived, ...c.project.outputHistory ?? []] }) } };
  });
  return changed ? { ...catalog, collections } : catalog;
}

/** Mark exact exports only. Collage rows for the same file always move together. */
export function markPublication(project: CreativeProject, files: PostDraft['media'], channel: Channel, published: boolean) {
  const requested = new Map(files.map((f) => [f.path, f.exportedAt]));
  if (!requested.size || requested.size !== files.length) return null;
  const available = new Map(availableMedia(project.outputs).map((o) => [o.path, o]));
  if (files.some((file) => available.get(file.path)?.exportedAt !== file.exportedAt)) return null;
  const matched = new Set<string>();
  const outputs = project.outputs.map((output) => {
    if (requested.get(output.path) !== output.exportedAt || !sameReceipt(output, available.get(output.path))) return output;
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
