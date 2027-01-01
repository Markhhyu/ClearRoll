import { pathKey } from '@shared/outputIdentity';
import type { FinishedPhoto } from '@shared/creativeProject';
import { saveProjectOutputs, type ProjectCheck } from '../state/library';
import type { ExportOutcome, FrameToExport } from './exporter';

// The file is already written. Even an unexpected registration error must not
// turn it into a failed export or prevent the batch from unlocking.
export async function registerOutputs(outputs: readonly FinishedPhoto[], checks?: Map<string, ProjectCheck>) {
  try {
    return await saveProjectOutputs(outputs, checks);
  } catch {
    return 'unconfirmed' as const;
  }
}

export function projectSource(frame: FrameToExport, carriesEdits = true) {
  const { params, noFilm, variant } = frame;
  return { source: frame.path.toLowerCase(), grade: {
    id: variant?.id ?? 'original', name: variant?.name ?? '', film: noFilm ? null : params.filmStock,
    paper: noFilm || params.scanFilm || !carriesEdits ? null : params.printStock,
  } };
}

/** Collect in completion order, including successful lanes before a stop. Commit the catalog once. */
export function projectExports() {
  const writes = new Map<string, FinishedPhoto>();
  const checks = new Map<string, ProjectCheck>();
  const receipts = new Map<string, ExportOutcome>();
  return {
    add(frame: FrameToExport, outcome: ExportOutcome) {
      if (outcome.kind !== 'written' || !frame.variant) return;
      receipts.set(pathKey(outcome.path), outcome);
      writes.set(pathKey(outcome.path), {
        ...projectSource(frame, outcome.carriesEdits), path: outcome.path,
        ...(outcome.contentSha256 && { contentSha256: outcome.contentSha256 }),
        exportedAt: Date.now(), width: outcome.width, height: outcome.height,
      });
    },
    flush: () => registerOutputs([...writes.values()], checks),
    check: (outcome: Extract<ExportOutcome, { kind: 'written' }>) =>
      receipts.get(pathKey(outcome.path)) === outcome ? checks.get(outcome.path) : undefined,
  };
}
