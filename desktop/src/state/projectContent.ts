import { fileRef, hasDigest, type ContentStatus, type OutputRef } from '@shared/outputIdentity';
import { availableMedia } from '@shared/publication';
import type { CreativeProject } from '@shared/creativeProject';
import { catalogPort } from '../ports/catalog';

// Never persist observations. Even a previous success in this session can be stale.
export async function inspectOutputs(id: string | null, files: OutputRef[], signal?: AbortSignal) {
  const results = new Map<string, ContentStatus>();
  const pending = files.filter(file => hasDigest(file.contentSha256));
  const port = catalogPort();
  const lookup = id === null ? port.pendingOutputStatus : (batch: OutputRef[]) => port.outputStatus?.(id, batch);
  for (let i = 0; lookup && i < pending.length && !signal?.aborted; i += 64) {
    const batch = pending.slice(i, i + 64).map(fileRef);
    try {
      const states = await lookup(batch);
      if (!Array.isArray(states) || states.length !== batch.length) continue;
      batch.forEach((item, index) => {
        const state = states[index];
        if (state === 'matched' || state === 'changed') results.set(item.path, state);
      });
    } catch { /* Missing command or unreadable registry. Never fall back to path existence. */ }
  }
  return results;
}

export async function verifyMedia(id: string, project: CreativeProject, refs: OutputRef[]) {
  const outputs = new Map(availableMedia(project.outputs).map(o => [o.path, o]));
  const unique = new Map<string, OutputRef>();
  for (const ref of refs) {
    const output = outputs.get(ref.path);
    if (!output || output.exportedAt !== ref.exportedAt ||
      (ref.contentSha256 !== undefined && ref.contentSha256 !== output.contentSha256)) return false;
    unique.set(output.path, output);
  }
  const states = await inspectOutputs(id, [...unique.values()]);
  return [...unique.keys()].every(path => states.get(path) === 'matched');
}
