import { useRef, useState, type ReactNode } from 'react';
import type { ProjectCollection } from '@shared/creativeProject';
import { parsePlan, exportPlan, PLAN_LIMIT } from '@shared/planMarkdown';
import { t } from '../i18n';
import { platform } from '../platform';
import { libraryStore } from '../state/library';

export type ImportedPlan = ReturnType<typeof parsePlan>;

// A deliberately inert preview. External Markdown must never fetch images,
// run HTML or open a path merely by being imported.
function inline(text: string) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) => i % 2 === 0 ? part :
    part.startsWith('**') ? <strong key={i}>{part.slice(2, -2)}</strong> : <code key={i}>{part.slice(1, -1)}</code>);
}
export function PlanPreview({ text }: { text: string }) {
  const nodes: ReactNode[] = [];
  let code = false;
  for (const [i, line] of text.split('\n').entries()) {
    const h = /^#{1,6}\s+(.+)/.exec(line);
    if (/^\s*(?:`{3,}|~{3,})/.test(line)) code = !code;
    else if (code) nodes.push(<pre key={i}>{line || ' '}</pre>);
    else if (h) nodes.push(<h4 key={i}>{inline(h[1]!)}</h4>);
    else if (line.startsWith('> ')) nodes.push(<blockquote key={i}>{inline(line.slice(2))}</blockquote>);
    else nodes.push(<div key={i}>{inline(line.replace(/^[-*+]\s+/, '• ') || ' ')}</div>);
  }
  return <div className="plan-markdown">{nodes}</div>;
}

export function PlanFiles({ current, onImport }: { current?: ProjectCollection; onImport: (draft: ImportedPlan) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [message, status] = useState('');
  const [pending, setPending] = useState(false);
  async function load(file: File) {
    setPending(true);
    try {
      if (!/\.(md|markdown)$/i.test(file.name) || file.size > PLAN_LIMIT) throw new Error();
      const text = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
      const draft = parsePlan(text, file.name, libraryStore.getState().catalog.entries);
      status('');
      onImport(draft);
    } catch { status(t('samples.mdError')); }
    finally { setPending(false); }
  }
  async function save() {
    if (!current) return;
    setPending(true);
    status('');
    try {
      const text = exportPlan(current, libraryStore.getState().catalog.entries, [t('samples.shotList'), t('samples.refs')]);
      if (new TextEncoder().encode(text).length > PLAN_LIMIT) throw new Error(t('samples.mdError'));
      const filename = current.name.replace(/[<>:"/\\|?*]/g, '_').slice(0, 110) + '.md';
      const destination = await platform().pickSave(t('samples.exportMd'), filename, 'md');
      if (!destination) return;
      await platform().writePlan(destination, text);
      status(t('samples.saved'));
    } catch (e) { status(String(e)); }
    finally { setPending(false); }
  }
  return <>
    <input ref={input} hidden type="file" accept=".md,.markdown" data-testid="plan-file" onChange={e => {
      const file = e.target.files?.[0];
      e.target.value = '';
      if (file) void load(file);
    }} />
    <button type="button" className="library-btn" data-testid="plan-import" disabled={pending}
      title={t('samples.mdTip')} onClick={() => input.current?.click()}>{t('samples.importMd')}</button>
    {current && <button type="button" className="library-btn" data-testid="plan-export" disabled={pending}
      title={t('samples.exportHint')} onClick={() => void save()}>{t('samples.exportMd')}</button>}
    {message && <small role="status">{message}</small>}
  </>;
}
