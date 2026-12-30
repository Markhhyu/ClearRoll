import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ProjectCollection } from '@shared/creativeProject';
import type { ContentStatus } from '@shared/outputIdentity';
import { availableMedia } from '@shared/publication';
import { inspectOutputs } from '../state/projectContent';

export type ReviewStatus = ContentStatus | 'checking';

/** Check only the open project. Do not attach mutable file state to the catalogue. */
export function useOutputReview({ id, project }: ProjectCollection) {
  const files = useMemo(() => availableMedia(project.outputs), [project.outputs]);
  const [snapshot, setSnapshot] = useState<{ files: typeof files; results: Map<string, ContentStatus> }>();
  const [epoch, setEpoch] = useState(0);
  const refresh = useCallback(() => setEpoch(n => n + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    setSnapshot(undefined);
    void inspectOutputs(id, files, controller.signal).then(results => {
      if (!controller.signal.aborted) setSnapshot({ files, results });
    });
    window.addEventListener('focus', refresh);
    return () => {
      controller.abort();
      window.removeEventListener('focus', refresh);
    };
  }, [files, id, epoch, refresh]);
  const status = useCallback((path: string): ReviewStatus => snapshot?.files === files
    ? snapshot.results.get(path) ?? 'unknown' : 'checking', [files, snapshot]);
  const invalidate = useCallback((path: string, state: ContentStatus) => {
    setSnapshot(current => current?.files !== files ? current
      : { files, results: new Map(current.results).set(path, state) });
  }, [files]);
  return { files, status, refresh, invalidate, checked: snapshot?.files === files };
}
