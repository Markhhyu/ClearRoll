import { describe, expect, it, vi } from 'vitest';

describe('agent child transport', () => {
  it('rejects immediately on a dead file service and tells the caller to reconnect', async () => {
    vi.resetModules();
    process.env.CLEARROLL_AGENT_APP = process.execPath;
    const { FileService } = await import('./io');
    const files = new FileService();
    try {
      const started = Date.now();
      await expect(files.call('status')).rejects.toThrow(/Reconnect|service exited|Failed/);
      expect(Date.now() - started).toBeLessThan(5000);
      await expect(files.call('status')).rejects.toThrow(/Reconnect/);
    } finally {
      files.stop();
      delete process.env.CLEARROLL_AGENT_APP;
    }
  });

  it('rejects a dead host request immediately instead of waiting for its timeout', async () => {
    vi.resetModules();
    process.env.CLEARROLL_AGENT_HOST = process.execPath;
    process.env.CLEARROLL_AGENT_RESOURCES = process.cwd();
    const { NativeHost } = await import('./io');
    const host = new NativeHost();
    try {
      const started = Date.now();
      await expect(host.request('hello', {}, { timeoutMs: 30000 })).rejects.toThrow(/exited|Reconnect|Failed/);
      expect(Date.now() - started).toBeLessThan(5000);
    } finally {
      host.stop();
      delete process.env.CLEARROLL_AGENT_HOST;
      delete process.env.CLEARROLL_AGENT_RESOURCES;
    }
  });
});
