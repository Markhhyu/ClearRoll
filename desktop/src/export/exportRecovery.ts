import { hasDigest, pathKey } from '@shared/outputIdentity';
import { t } from '../i18n';
import { platform } from '../platform';
import type { ExportTargets } from './exportDelivery';
import type { ReceiptRow } from './BatchReceipt';

// Display and exclusion only. Never open, inspect or register a path from
// this list. A previous desktop process cannot authorize project writes.
export interface Reminder {
  id: string;
  source: string;
  path: string;
  overwrite: boolean;
  recipeSnapshot: string;
  digest?: string;
}

const file = 'pending-review.json';
const unavailable = () => new Error(t('exportPage.reviewUnavailable'));
function valid(rows: unknown): rows is Reminder[] {
  const text = (value: unknown) => typeof value === 'string' && value.length > 0 && value.length <= 32768;
  return Array.isArray(rows) && rows.length <= 32 && rows.every(r =>
    r && text(r.id) && text(r.source) && text(r.path) && text(r.recipeSnapshot) &&
    typeof r.overwrite === 'boolean' && (r.digest === undefined || hasDigest(r.digest))) &&
    new Set(rows.map(r => r.id)).size === rows.length;
}

export async function loadReminders(): Promise<Reminder[]> {
  if (platform().kind !== 'tauri') return [];
  const rows = await platform().storeRead('Export', file).catch(() => { throw unavailable(); });
  if (rows === null) return [];
  if (!valid(rows)) throw unavailable();
  return rows;
}

async function save(rows: Reminder[]) {
  // Leave space for native pretty-printing. Never evict an unresolved row.
  if (!valid(rows) || new TextEncoder().encode(JSON.stringify(rows)).length > 512 * 1024) throw unavailable();
  await platform().storeWrite('Export', file, rows).catch(() => { throw unavailable(); });
}

export async function dismissReminder(id: string) {
  const lease = await platform().workspaceBegin();
  try {
    const rows = await loadReminders();
    const keep = rows.filter(row => row.id !== id);
    if (rows.length !== keep.length) await save(keep);
    return keep;
  } finally {
    await platform().workspaceEnd(lease);
  }
}

/** Owned by one export. Every batch protects unresolved names, but only a
 * single photo writes a new reminder. Never rewrite a growing list per lane. */
export class ExportRecovery {
  private previous: Reminder[] = [];
  current?: Reminder;

  constructor(private readonly update: (rows: Reminder[]) => void) {}

  async begin(paths: string[], targets: ExportTargets) {
    const lease = await platform().workspaceBegin();
    try {
      this.previous = await loadReminders();
      this.update(this.previous);
      const blocked = new Set(this.previous.map(row => pathKey(row.source)));
      if (paths.some(path => blocked.has(pathKey(path)))) throw new Error(t('exportPage.reviewHint'));
      for (const row of this.previous) targets.hold(row.path);
      return lease;
    } catch (error) {
      await platform().workspaceEnd(lease);
      throw error;
    }
  }

  async prepare(source: string, recipeSnapshot: string, target: { path: string; overwrite: boolean }) {
    const next = { id: crypto.randomUUID(), source, recipeSnapshot, path: target.path, overwrite: target.overwrite };
    await save([...this.previous, next]);
    this.current = next;
  }

  // Keep the original reminder if the receipt cannot be persisted. Neither
  // this update nor cleanup may suppress registration or change file counts.
  async finish(row: ReceiptRow, register: () => Promise<boolean>) {
    let item = this.current;
    const result = row.outcome;
    if (item && result.kind === 'written' && result.contentSha256) {
      try {
        // A second window may still show the pre-receipt warning. Its
        // dismissal must not remove evidence it has never displayed.
        const received = { ...item, id: crypto.randomUUID(), digest: result.contentSha256 };
        await save([...this.previous, received]);
        item = received;
      } catch { /* The dispatch reminder still protects this job. */ }
    }
    const registered = await register();
    if (!item) return;
    if (result.kind !== 'unconfirmed' && result.kind !== 'interrupted' &&
        (result.kind !== 'written' || registered)) {
      try {
        await save(this.previous);
        return;
      } catch { /* Keep review visible until explicitly resolved. */ }
    }
    this.update([...this.previous, item]);
  }
}
