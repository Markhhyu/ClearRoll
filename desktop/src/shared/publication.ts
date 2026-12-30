import { pathKey } from './outputIdentity';

export const CHANNELS = ['rednote', 'douyin', 'wechat', 'instagram', 'zhihu'] as const;
export type Channel = typeof CHANNELS[number];
export const MOODS = ['light', 'fun', 'quiet'] as const;
export type Mood = typeof MOODS[number];
export interface PostDraft {
  title: string;
  body: string;
  tags: string;
  activity: string;
  detail: string;
  music?: string;
  mood: Mood;
  media: { path: string; exportedAt: number }[];
}
export type PostDrafts = Partial<Record<Channel, PostDraft>>;

type FileRef = PostDraft['media'][number];

export function availableMedia<T extends FileRef>(outputs: T[]): T[] {
  const byPath = new Map<string, T>();
  for (const o of outputs) if (!byPath.has(pathKey(o.path))) byPath.set(pathKey(o.path), o);
  return [...byPath.values()];
}

function record(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === 'object' && !Array.isArray(v);
}

export function readDrafts(raw: unknown, outputs: FileRef[]): PostDrafts {
  const result: PostDrafts = {};
  if (!record(raw)) return result;
  // Use the same newest-first file identity as the media picker; old rows
  // may remain in a legacy project but must not rebind the current file.
  const available = new Map(availableMedia(outputs).map((o) => [o.path, o.exportedAt]));
  const field = (v: unknown) => typeof v === 'string' ? v : '';
  for (const channel of CHANNELS) {
    const d = raw[channel];
    if (!record(d)) continue;
    const seen = new Set<string>();
    const media: FileRef[] = [];
    for (const file of Array.isArray(d.media) ? d.media : []) {
      if (!record(file) || typeof file.path !== 'string' || typeof file.exportedAt !== 'number'
        || seen.has(file.path) || available.get(file.path) !== file.exportedAt) continue;
      seen.add(file.path);
      media.push({ path: file.path, exportedAt: file.exportedAt });
    }
    result[channel] = { media, title: field(d.title), body: field(d.body), tags: field(d.tags),
      ...(field(d.music) && { music: field(d.music) }),
      detail: field(d.detail), activity: field(d.activity), mood: MOODS.find((m) => m === d.mood) ?? 'light' };
  }
  return result;
}

/** Only include fields explicitly presented as public copy. Never include source paths or planning notes. */
export function postText(draft: PostDraft) {
  return [draft.title, draft.body, [draft.tags, draft.activity].map((s) => s.trim()).filter(Boolean).join(' ')]
    .map((s) => s.trim()).filter(Boolean).join('\n\n');
}

export function moveMedia(files: FileRef[], from: number, to: number) {
  if (!files[from] || !files[to] || from === to) return files;
  const next = [...files];
  next.splice(to, 0, ...next.splice(from, 1));
  return next;
}
