// Bundle-time adapter: no browser/webview is loaded by the CLI.
import type { NativeHost } from './io';
import type { ExportHostPort } from '../src/ports/exportHost';
import type { ProbeResult } from '@shared/protocol';
let connection:NativeHost;
export function setHost(h:NativeHost){connection=h}
export const exportHostPort = (): Pick<ExportHostPort, 'endpoint' | 'probe'> => ({
  endpoint: () => ({
    async request(method, params, options) {
      const { result, payload } = await connection.request(method, params, options);
      if (!result || typeof result !== 'object' || Array.isArray(result)) {
        throw new Error(`Invalid ${method} response from the engine`);
      }
      return { result: result as Record<string, unknown>, payload };
    },
  }),
  probe: (path) => connection.result<ProbeResult>('probe', { path }),
});
