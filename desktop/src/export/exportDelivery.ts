import { t } from '../i18n';
import { platform } from '../platform';
import type { ExportEndpoint } from '../ports/exportHost';
import type { FrameToExport, PreparedExportFrame } from './exporter';

// Lexical aliases only. The host's atomic no-replace is still authoritative.
export function pathKey(path: string) {
  const windows = /^(?:[a-z]:|[\\/]{2})/i.test(path);
  const name = windows
    ? path.replace(/\\/g, '/').toLowerCase().replace(/^\/\/\?\/unc\//, '//').replace(/^\/\/\?\//, '')
    : path;
  const root = name.match(/^(?:[a-z]:\/|\/\/|\/)/i)?.[0] ?? '';
  const parts: string[] = [];
  for (const part of name.slice(root.length).split('/')) {
    if (!part || part === '.') continue;
    if (part === '..') {
      if (parts.length > (root === '//' ? 2 : 0) && parts.at(-1) !== '..') parts.pop();
      else if (!root) parts.push(part);
    } else {
      parts.push(windows ? part.replace(/[. ]+$/, '') : part);
    }
  }
  return root + parts.join('/');
}

/** One batch owns these names. Never reuse a possibly written name on a later lane. */
export class ExportTargets {
  private unknownInputs = false;
  get unreadablePair() { return this.unknownInputs; }
  private readonly reserved = new Set<string>();
  private readonly writers = new Map<string, Promise<unknown>>();

  constructor(items: readonly PreparedExportFrame[] = [], pendingOutputs: readonly string[] = []) {
    // These names may still be committed by a previous batch, even if a
    // filesystem check cannot see them yet.
    for (const path of pendingOutputs) this.hold(path);
    this.protectInputs(items);
  }

  // Each refresh may refer to different originals. A later success cannot
  // establish what an unreadable pair referenced on a previous attempt.
  protectInputs(items: readonly PreparedExportFrame[]) {
    for (const item of items) {
      this.hold(item.path);
      if ('frame' in item) this.protect(item.frame);
      else if (item.pairInputs === null) this.unknownInputs = true;
      else for (const path of item.pairInputs ?? []) this.hold(path);
    }
  }

  protect(frame: FrameToExport) {
    this.hold(frame.path);
    if (frame.pair?.left) this.hold(frame.pair.left.path);
    if (frame.pair?.right) this.hold(frame.pair.right.path);
  }

  hold(path: string) { this.reserved.add(pathKey(path)); }
  has(path: string) { return this.reserved.has(pathKey(path)); }

  async reserve(path: string, exists: (path: string) => Promise<boolean>) {
    const key = pathKey(path);
    if (this.reserved.has(key) || await exists(path) || this.reserved.has(key)) return false;
    this.reserved.add(key);
    return true;
  }

  // Reconsider the path after the previous writer settles, even if it failed.
  async writeInOrder<T>(path: string, write: () => Promise<T>): Promise<T> {
    const key = pathKey(path);
    const next = (this.writers.get(key) ?? Promise.resolve()).catch(() => {}).then(write);
    this.writers.set(key, next);
    try {
      return await next;
    } finally {
      if (this.writers.get(key) === next) this.writers.delete(key);
    }
  }
}

type Target = { path: string; overwrite: boolean };
export type UnconfirmedExport = {
  kind: 'unconfirmed';
  path: string;
  overwrite: boolean;
  observation: 'present' | 'existing' | 'unseen' | 'unavailable';
  message: string;
};

// A stat cannot prove who wrote a file, or rule out an in-flight commit.
// Only inspect the requested path. Never re-send the request on missing evidence.
export async function checkTarget(target: Target): Promise<UnconfirmedExport> {
  const { path } = target;
  let observation: UnconfirmedExport['observation'];
  try {
    const present = await platform().pathExists(path);
    observation = present ? (target.overwrite ? 'existing' : 'present') : 'unseen';
  } catch {
    observation = 'unavailable';
  }
  const messages = {
    present: 'exporter.checkPresent', existing: 'exporter.checkExisting',
    unseen: 'exporter.checkUnseen', unavailable: 'exporter.checkUnavailable',
  } as const;
  return { kind: 'unconfirmed', path, overwrite: target.overwrite, observation, message: t(messages[observation], { path }) };
}

export async function verifyExport(target: Target, send: () => ReturnType<ExportEndpoint['request']>) {
  let reply;
  try {
    reply = await send();
  } catch (error) {
    // The CLI/MCP adapter may refuse the destination before sending anything.
    // Do not probe a refused path as if it had a missing write receipt.
    if (error instanceof Error && 'refused' in error && error.refused === true) throw error;
    const code = (error as { code?: string } | null)?.code;
    if (code === 'destination_exists' ||
        (code === 'io_error' && error instanceof Error && error.message.startsWith('destination exists: '))) {
      return { kind: 'conflict' } as const;
    }
    // finish_export_write can return io_error after the atomic commit.
    if (code === 'io_error' && error instanceof Error && error.message.startsWith('cannot stat written file: '))
      return checkTarget(target);
    if (code && ['bad_request', 'not_found', 'decode_failed', 'engine_error', 'unsupported', 'watermark_error',
      'cancelled', 'io_error', 'not_running'].includes(code))
      throw error;
    return checkTarget(target);
  }
  const { path, width, height, bytes, timings_ms } = reply?.result ?? {};
  if (reply?.payload?.byteLength !== 0 || path !== target.path ||
      (bytes !== undefined && (typeof bytes !== 'number' || !Number.isSafeInteger(bytes) || bytes <= 0)) ||
      typeof width !== 'number' || !Number.isSafeInteger(width) || width <= 0 ||
      typeof height !== 'number' || !Number.isSafeInteger(height) || height <= 0)
    return checkTarget(target);
  return { kind: 'confirmed', width, height, timings: timings_ms } as const;
}
