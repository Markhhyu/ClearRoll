import { pathKey } from '@shared/outputIdentity';
import type { FinishedPhoto } from '@shared/creativeProject';
import { saveProjectOutputs } from '../state/library';
import type { ExportOutcome, FrameToExport } from './exporter';

// The file is already written. Even an unexpected registration error must not
// turn it into a failed export or prevent the batch from unlocking.
export async function registerOutputs(outputs: readonly FinishedPhoto[]) {
  try {
    return await saveProjectOutputs(outputs);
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
  return {
    add(frame: FrameToExport, outcome: ExportOutcome) {
      if (outcome.kind !== 'written' || !frame.variant) return;
      writes.set(pathKey(outcome.path), {
        ...projectSource(frame, outcome.carriesEdits), path: outcome.path,
        ...(outcome.contentSha256 && { contentSha256: outcome.contentSha256 }),
        exportedAt: Date.now(), width: outcome.width, height: outcome.height,
      });
    },
    flush: () => registerOutputs([...writes.values()]),
  };
}
