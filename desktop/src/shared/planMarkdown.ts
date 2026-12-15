import type { CatalogEntry } from './catalog';
import type { ProjectCollection } from './creativeProject';

export const PLAN_LIMIT = 1024 * 1024;
const shotHeading = /^#{2,3}\s+(?:拍摄清单|分镜清单|拍摄计划|分镜|镜头清单|shots?|shot[ -]?list)\s*[:：]?\s*$/i;
const bullet = /^\s*(?:[-*+]|\d+[.)])\s+(.+?)\s*$/;
const marker = '<!-- clearroll:shots -->';
const sampleHeader = '<!-- clearroll:samples -->';
export function parsePlan(source: string, fallback: string, entries: CatalogEntry[] = []) {
  const text = source.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n').trim();
  if (!text || text.includes('\0') || new TextEncoder().encode(text).length > PLAN_LIMIT) throw new Error('Invalid Markdown');
  const lines = text.split('\n');
  const first = /^#\s+(.+)$/.exec(lines[0]!);
  const name = (first?.[1] ?? fallback.replace(/\.(md|markdown)$/i, '')).trim();
  if (first) lines.shift();
  const known = new Map(entries.filter(e => e.sample).map(e => [e.sample!.id, e.path]));
  const shots: string[] = [], body: string[] = [], references: string[] = [];
  const generated = lines.includes(marker);
  let fence = '';
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]!;
    const code = /^\s{0,3}(`{3,}|~{3,})/.exec(line)?.[1];
    if (code || fence) {
      if (!fence) fence = code!;
      else if (code?.startsWith(fence) && line.trim() === code) fence = '';
      body.push(line);
      continue;
    }
    if (line === sampleHeader && /^## /.test(lines[i + 1] ?? '')) {
      const title = lines[++i]!;
      const missing: string[] = [];
      while (i + 1 < lines.length && !/^#/.test(lines[i + 1]!)) {
        const ref = lines[++i]!;
        const id = /<!-- sample:([\w-]+) -->\s*$/.exec(ref)?.[1];
        const path = id && known.get(id);
        if (path) references.push(path);
        else if (ref.trim()) missing.push(ref.replace(/\s*<!-- sample:[\w-]+ -->\s*$/, ''));
      }
      if (missing.length) body.push(title, ...missing);
      continue;
    }
    if (generated ? line === marker : shotHeading.test(line.trim())) {
      const heading = i + (generated ? 1 : 0);
      let start = heading + 1;
      while (start < lines.length && !lines[start]!.trim()) start++;
      const items: string[] = [];
      let end = start;
      for (; end < lines.length; end++) {
        const value = lines[end]!;
        if (!value.trim()) continue;
        const m = bullet.exec(value);
        if (!m) break;
        items.push(m[1]!);
      }
      if (items.length && (generated || end === lines.length || /^#/.test(lines[end]!))) {
        shots.push(...items);
        i = end - 1;
        continue;
      }
    }
    body.push(line);
  }
  return { name, brief: body.join('\n').trim(), shots, references: [...new Set(references)] };
}

export function exportPlan(c: ProjectCollection, entries: CatalogEntry[], headings: [string, string]) {
  const sections = ['# ' + c.name, c.project.brief, marker + '\n## ' + headings[0] + '\n' +
    c.project.shots.map(s => '- ' + s.title.replace(/[\r\n]+/g, ' ')).join('\n')];
  const refs = entries.filter(e => e.sample?.projects.includes(c.id)).map(e => {
    const label = [e.name, ...e.sample!.tags].join(' · ').replace(/[\r\n]+/g, ' ').replace(/[\\`*_[\]<>]/g, '\\$&');
    return '- ' + label + ' <!-- sample:' + e.sample!.id + ' -->';
  });
  if (refs.length) sections.push(sampleHeader + '\n## ' + headings[1] + '\n' + refs.join('\n'));
  return sections.filter(Boolean).join('\n\n') + '\n';
}
