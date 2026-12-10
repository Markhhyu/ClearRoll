import { host } from '../../host/client';
import type { ExportHostPort } from '../../ports/exportHost';

export function createTauriExportHostPort(): ExportHostPort {
  return {
    probe: (path) => host().probe(path),
    endpoint: () => host().transport,
    renderProof: (params) => host().renderProof(params),
    exportCube: (stock, path) => host().exportCube(stock, path),
  };
}
