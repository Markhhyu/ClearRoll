import { findSamples, type SampleChange } from '@shared/samples';
import { parsePlan, exportPlan } from '@shared/planMarkdown';
import { isProject } from '@shared/creativeProject';
import { t } from '../i18n';
import { changeSamples, libraryStore, saveProject } from '../state/library';

export type SampleArgs = {
  action?: string; tag?: string; projectId?: string; query?: string;
  markdown?: string; name?: string; restoreLinks?: boolean;
  paths?: string[]; offset?: number; limit?: number;
};

export async function sampleControl(tool: string, a: SampleArgs) {
  const { catalog, open } = libraryStore.getState();
  const projects = catalog.collections.filter(isProject);
  const project = projects.find(p => p.id === a.projectId);
  const { action, projectId, tag, paths } = a;
  if (projectId && !project) throw new Error('Unknown project');
  if (tool === 'live_plan') {
    if (action === 'list') return { projects: projects.map(p => ({
      projectId: p.id, name: p.name, shots: p.project.shots.length,
      samples: findSamples(catalog.entries, '', p.id).length,
    })) };
    if (action === 'export' && project) {
      return { markdown: exportPlan(project, catalog.entries, [t('samples.shotList'), t('samples.refs')]) };
    }
    if (action !== 'import' || !a.markdown || projectId || !open) throw new Error('Expected projectId for export or new Markdown in the open library');
    const draft = parsePlan(a.markdown, a.name ?? '', catalog.entries);
    const refs = a.restoreLinks ? draft.references : [];
    const titles = draft.shots.length ? draft.shots : [t('samples.general')];
    const id = await saveProject(draft.name, draft.brief, titles.map(title => ({ title })), undefined, refs);
    if (!id) throw new Error('Unable to save plan. Include # title or supply name.');
    return { projectId: id, shots: titles.length, linked: refs.length };
  }
  if (action === 'list') {
    const rows = findSamples(catalog.entries, tag, projectId, a.query);
    const start = a.offset ?? 0;
    return { total: rows.length, rows: rows.slice(start, start + (a.limit ?? 100)).map(e => ({
      path: e.path, name: e.name, ...e.sample,
    })) };
  }
  if (!open || !paths?.length || new Set(paths).size !== paths.length) throw new Error('Select exact catalog paths in the open library');
  let change: SampleChange;
  if (action === 'add' || action === 'remove') change = { action };
  else if ((action === 'tag' || action === 'untag') && tag) change = { action, tag };
  else if ((action === 'link' || action === 'unlink') && projectId) change = { action, projectId };
  else throw new Error('Missing tag or projectId');
  await changeSamples(paths, change);
  return { updated: paths.length };
}
