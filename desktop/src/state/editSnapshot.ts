import { decodeSidecar, type Sidecar } from '@shared/sidecar';
import { platform } from '../platform';

export interface EditSnapshot { raw: unknown; token: unknown }

export async function readEditSnapshot(path: string): Promise<EditSnapshot> {
  const port = platform();
  if (port.sidecarSnapshot) {
    const snapshot = await port.sidecarSnapshot(path);
    if (!snapshot?.token?.stamp || snapshot.raw === undefined) throw new Error('Missing edit revision');
    return snapshot;
  }
  // The browser store has no native file revisions.
  const raw = await port.sidecarLoad(path);
  return { raw, token: (raw as { _spkRevision?: unknown } | null)?._spkRevision };
}

export function editableSidecar({ raw, token }: EditSnapshot, defaults: () => Sidecar): Sidecar {
  // A receipt alone must not count as a saved recipe or suppress new-photo defaults.
  const sc = raw == null ? defaults() : decodeSidecar(raw);
  return token === undefined ? sc : { ...sc, raw: { ...sc.raw, _spkRevision: token } };
}
