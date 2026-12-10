import type { DisplayImage } from '@shared/displayImage';
import type { ProbeResult, RenderProofResult } from '@shared/protocol';

export interface ProofReply extends DisplayImage {
  proof: RenderProofResult;
}

/** An interactive host or an independent batch lane can handle these requests. */
export interface ExportEndpoint {
  request(method: 'export_frame' | 'export_cineon' | 'cancel', params: Record<string, unknown>,
    options?: { timeoutMs?: number }): Promise<{ result: Record<string, unknown>; payload: Uint8Array }>;
}

export interface ExportHostPort {
  probe(path: string): Promise<ProbeResult>;
  endpoint(): ExportEndpoint;
  renderProof(params: Record<string, unknown> & { generation: number }): Promise<ProofReply>;
  exportCube(printStock: string, path: string): Promise<{ path: string }>;
}

let installed: ExportHostPort | null = null;

export function installExportHostPort(port: ExportHostPort): void {
  installed = port;
}

export function exportHostPort(): ExportHostPort {
  if (!installed) throw new Error('export host port is not installed');
  return installed;
}
