import type { FinishedPhoto } from '@shared/creativeProject';
import { saveProjectOutputs } from '../state/library';
import type { ExportOutcome, FrameToExport } from './exporter';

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
      writes.set(outcome.path.toLowerCase(), {
        ...projectSource(frame, outcome.carriesEdits), path: outcome.path,
        exportedAt: Date.now(), width: outcome.width, height: outcome.height,
      });
    },
    flush: () => saveProjectOutputs([...writes.values()]),
  };
}
