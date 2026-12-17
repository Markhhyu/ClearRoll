import { hostPort } from '../ports/host';
import type { HelloResult } from '@shared/protocol';

export function navigationV2(hello: HelloResult | null | undefined) {
  return hello?.capabilities?.raw_navigation_v2 === true;
}

// An open and an embedded thumbnail have no session yet. A redecode still
// belongs to the committed editor until its replacement is safe to install.
const jobs = new Map<string, string>();
let serial = 0;

export async function navigationRequest<T>(hello: HelloResult | null | undefined, session: string,
  invoke: (...progress: [] | [string]) => Promise<T>): Promise<T> {
  if (!navigationV2(hello)) return invoke();
  const id = 'navigation-' + ++serial;
  jobs.set(id, session);
  try {
    return await invoke(id);
  } finally {
    jobs.delete(id);
  }
}

export function cancelNavigationRequests(session = '') {
  for (const [id, owner] of jobs) {
    if (owner !== session) continue;
    jobs.delete(id);
    void Promise.resolve(hostPort().cancel?.(owner, id)).catch(() => {});
  }
}
