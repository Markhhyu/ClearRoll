import { hasDigest, pathKey } from '@shared/outputIdentity';
import { t } from '../i18n';
import { platform } from '../platform';
import type { ExportTargets, InputProtection } from './exportDelivery';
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
  /** The path is a proposed name only. No request was sent for this entry. */
  waiting?: true;
  group?: string;
  inputs?: InputProtection;
}

export const reminderLimit = 32;
type Plan = Pick<Reminder, 'source' | 'path' | 'recipeSnapshot'>;
const file = 'pending-review.json';
const unavailable = () => new Error(t('exportPage.reviewUnavailable'));
function valid(rows: unknown): rows is Reminder[] {
  const text = (value: unknown) => typeof value === 'string' && value.length > 0 && value.length <= 32768;
  return Array.isArray(rows) && rows.length <= reminderLimit && rows.every(r =>
    r && text(r.id) && text(r.source) && text(r.path) && text(r.recipeSnapshot) &&
    typeof r.overwrite === 'boolean' && (r.group === undefined || text(r.group)) &&
    (r.inputs === undefined || (text(r.group) && Array.isArray(r.inputs?.paths) &&
      r.inputs.paths.every(text) && typeof r.inputs.unreadablePair === 'boolean')) &&
    (r.waiting === undefined || (r.waiting === true && r.digest === undefined && !r.overwrite)) &&
    (r.digest === undefined || hasDigest(r.digest))) &&
    new Set(rows.map(r => r.id)).size === rows.length &&
    rows.every(row => !row.group || rows.some(other => other.group === row.group && other.inputs));
}

// Store one exclusion list per batch. It must outlive the first photo if
// that photo is reviewed first or only another lane is still unconfirmed.
function retainInputs(rows: Reminder[], keep: Reminder[]) {
  for (const row of rows) {
    if (!row.inputs || keep.includes(row)) continue;
    const index = keep.findIndex(item => item.group === row.group);
    if (index !== -1) keep[index] = { ...keep[index]!, inputs: row.inputs };
  }
  return keep;
}

export async function loadReminders(): Promise<Reminder[]> {
  if (platform().kind !== 'tauri') return [];
  const rows = await platform().storeRead('Export', file).catch(() => { throw unavailable(); });
  if (rows === null) return [];
  if (!valid(rows)) throw unavailable();
  return rows;
}

function checkCapacity(rows: Reminder[]) {
  // Leave space for native pretty-printing. Never evict an unresolved row.
  if (!valid(rows) || new TextEncoder().encode(JSON.stringify(rows)).length > 512 * 1024) throw unavailable();
}

async function save(rows: Reminder[]) {
  checkCapacity(rows);
  await platform().storeWrite('Export', file, rows).catch(() => { throw unavailable(); });
}

export async function dismissReminder(id: string) {
  const lease = await platform().workspaceBegin();
  try {
    const rows = await loadReminders();
    const keep = retainInputs(rows, rows.filter(row => row.id !== id));
    if (rows.length !== keep.length) await save(keep);
    return keep;
  } finally {
    await platform().workspaceEnd(lease);
  }
}

/** A batch owns the workspace lease, but its lanes can overlap. Publish a
 * whole snapshot atomically and only advance memory after that write. */
export class ExportRecovery {
  private previous: Reminder[] = [];
  private pending = new Map<number, Reminder>();
  private writes = Promise.resolve();

  constructor(private readonly update: (rows: Reminder[]) => void) {}

  at(index: number) { return this.pending.get(index); }
  get active() { return this.pending.size > 0; }

  async begin(paths: string[], targets: ExportTargets, plan: readonly (Plan | null)[] = [], inputs?: InputProtection) {
    const lease = await platform().workspaceBegin();
    try {
      this.previous = await loadReminders();
      this.update(this.previous);
      const blocked = new Set(this.previous.map(row => pathKey(row.source)));
      if (paths.some(path => blocked.has(pathKey(path)))) throw new Error(t('exportPage.reviewHint'));
      for (const row of this.previous) {
        targets.hold(row.source);
        if (row.inputs) targets.protectSnapshot(row.inputs);
        if (!row.waiting) targets.hold(row.path);
      }

      const queued = new Map<number, Reminder>();
      const group = plan.length ? crypto.randomUUID() : undefined;
      plan.forEach((item, index) => {
        if (!item) return;
        queued.set(index, { ...item, id: crypto.randomUUID(), overwrite: false, waiting: true, group,
          ...(!queued.size && { inputs: inputs ?? { paths, unreadablePair: false } }) });
      });
      if (queued.size) {
        // Reserve space for every receipt and the longest suffix (-9999)
        // before sending the first photo. Never evict an older reminder.
        checkCapacity([...this.previous, ...Array.from(queued.values(), item =>
          ({ ...item, waiting: undefined, path: item.path + '-9999', digest: '0'.repeat(64) }))]);
        await save([...this.previous, ...queued.values()]);
        this.pending = queued;
      }
      return lease;
    } catch (error) {
      await platform().workspaceEnd(lease);
      throw error;
    }
  }

  private replace(index: number, next: Reminder) {
    const write = this.writes.then(async () => {
      const updated = new Map(this.pending);
      updated.set(index, next);
      await save([...this.previous, ...updated.values()]);
      this.pending = updated;
    });
    // A failed lane cannot suppress another lane's receipt.
    this.writes = write.catch(() => {});
    return write;
  }

  async prepare(source: string, recipeSnapshot: string, target: { path: string; overwrite: boolean }, index = 0) {
    await this.replace(index, {
      ...this.at(index), waiting: undefined, id: crypto.randomUUID(), source, recipeSnapshot,
      path: target.path, overwrite: target.overwrite,
    });
  }

  async received(index: number, result: ReceiptRow['outcome']) {
    const item = this.at(index);
    if (!item || result.kind !== 'written' || !result.contentSha256) return;
    try {
      // An old window may only have seen the previous stage or suffix.
      await this.replace(index, { ...item, id: crypto.randomUUID(), digest: result.contentSha256 });
    } catch { /* The dispatch reminder still protects this job. */ }
  }

  async finish(rows: readonly ReceiptRow[], register: () => Promise<boolean>) {
    await this.writes;
    const registered = await register();
    // Registration has an aggregate result. A partial failure cannot identify
    // which completed photos are safe to remove from review.
    const keep = [...this.pending].filter(([index]) => {
      const kind = rows[index]?.outcome.kind;
      return kind === 'unconfirmed' || kind === 'interrupted' || (kind === 'written' && !registered);
    }).map(([, item]) => item);
    if (keep.length !== this.pending.size) {
      retainInputs([...this.pending.values()], keep);
      try {
        await save([...this.previous, ...keep]);
      } catch {
        this.update([...this.previous, ...this.pending.values()]);
        return;
      }
    }
    this.update([...this.previous, ...keep]);
  }
}
