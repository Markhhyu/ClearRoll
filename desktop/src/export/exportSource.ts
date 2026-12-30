import { t } from '../i18n';
import { frameCache } from '../ports/frameCache';
import { matchesPreviewRevision, readPreviewSnapshot } from '../state/editSnapshot';
import type { FrameToExport, SelectedExportFrame } from './exporter';

// Native key derivation stats each file afresh via source_revision::read.
// This does not require an enabled disk cache or read/write cached pixels.
// The sidecar is deliberately absent: the submitted recipe stays frozen
// even if a later edit is saved before this lane runs.
const changed = () => new Error(t('exporter.sourceChanged'));

export async function sourceKey(sources: string[]) {
  const key = await frameCache().key({ kind: 'original', sources, configuration: { scope: 'export-source' } })
    .catch(() => null);
  if (typeof key !== 'string' || !/^[a-f0-9]{64}$/.test(key)) throw changed();
  return key;
}

export async function captureSource(path: string, current: SelectedExportFrame | null) {
  const key = await sourceKey([path]);
  if (current) {
    // Do not pair the pixels already open in the editor with a replacement
    // at the same path. The preview stamp also exists before the first save.
    const disk = await readPreviewSnapshot(path).catch(() => null);
    if (!disk || !matchesPreviewRevision(disk.token, current.sidecar.raw._spkRevision)) throw changed();
  }
  return key;
}

export async function verifySource(frame: FrameToExport) {
  if (!frame.sourceKey || frame.sourceKey !== await sourceKey([frame.path])) throw changed();
  if (frame.pair) {
    const { left, right } = frame.pair;
    if (!left || !right || frame.pairKey !== await sourceKey([left.path, right.path])) throw changed();
  }
}
