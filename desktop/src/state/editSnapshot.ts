import { decodeSidecar, type Sidecar } from '@shared/sidecar';
import { jsonEqual } from '@shared/params';
import { platform } from '../platform';

export interface EditSnapshot { raw: unknown; token: unknown }

export function readEditSnapshot(path: string) { return readSnapshot(path, 'edit'); }
export function readPreviewSnapshot(path: string) { return readSnapshot(path, 'preview'); }

async function readSnapshot(path: string, intent: 'preview' | 'edit'): Promise<EditSnapshot> {
  const port = platform();
  if (port.sidecarSnapshot) {
    const snapshot = await port.sidecarSnapshot(path, intent);
    if (typeof snapshot?.token?.stamp !== 'string' || !snapshot.token.stamp.trim() || snapshot.raw === undefined) {
      throw new Error('Missing edit revision');
    }
    return snapshot;
  }
  if (port.kind === 'tauri') throw new Error('Missing edit revision');
  // The browser store has no native file revisions.
  const raw = await port.sidecarLoad(path);
  return { raw, token: (raw as { _spkRevision?: unknown } | null)?._spkRevision };
}

/** The native stamp covers the full receipt, source and resolved record.
 * Browser stores have no such stamp and compare their original values. */
export function matchesPreviewRevision(preview: unknown, editor: unknown) {
  const stamp = (value: unknown) => (value as { stamp?: unknown } | null)?.stamp;
  const expected = stamp(preview);
  return typeof expected === 'string' && expected.trim() ? expected === stamp(editor) : jsonEqual(preview, editor);
}

/** Attach the target's original receipt after projection. A first-edit
 * receipt must not make a fresh target look like an existing recipe. */
export function withEditReceipt(raw: Record<string, unknown>, token: unknown) {
  return token === undefined ? raw : { ...raw, _spkRevision: token };
}

export function editableSidecar({ raw, token }: EditSnapshot, defaults: () => Sidecar): Sidecar {
  // A receipt alone must not count as a saved recipe or suppress new-photo defaults.
  const sc = raw == null ? defaults() : decodeSidecar(raw);
  return token === undefined ? sc : { ...sc, raw: withEditReceipt(sc.raw, token) };
}
