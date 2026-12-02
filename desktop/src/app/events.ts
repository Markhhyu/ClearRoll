// events.ts - the small, typed event surface commands and plugins share.
//
// W2 draft. The names are a contract: a plugin hook (L2/L3) subscribes here,
// so a rename is a compatibility break. Keep the list short and semantic;
// add a payload field, not a new event, when the change is additive.

export interface AppEvents {
  'document.opened': { path: string; session: string | null };
  'document.closed': { path: string };
  'render.landed': { tier: 'live' | 'preview' | 'full'; width: number; height: number; ms: number };
  'export.finished': { path: string; bytes: number };
  'selection.changed': { path: string | null; count: number };
  'pack.installed': { id: string; version: string };
}

export type AppEventName = keyof AppEvents;

interface Failure {
  readonly event: AppEventName;
  readonly error: unknown;
}

export class EventBus {
  private readonly listeners = new Map<AppEventName, Set<(payload: unknown) => void>>();
  private readonly failures: Failure[] = [];

  /** Returns the unsubscribe function. Subscribing twice is two calls. */
  on<K extends AppEventName>(name: K, listener: (payload: AppEvents[K]) => void): () => void {
    let set = this.listeners.get(name);
    if (!set) {
      set = new Set();
      this.listeners.set(name, set);
    }
    const wrapped = listener as unknown as (payload: unknown) => void;
    set.add(wrapped);
    return () => { set.delete(wrapped); };
  }

  /**
   * Synchronous by design: a listener that renders or writes must finish
   * before the caller moves on. One listener throwing does not starve the
   * others; the error is kept in `failuresFor` for the caller to report.
   */
  emit<K extends AppEventName>(name: K, payload: AppEvents[K]): void {
    const set = this.listeners.get(name);
    if (!set) return;
    for (const listener of [...set]) {
      try {
        listener(payload);
      } catch (error) {
        this.failures.push({ event: name, error });
      }
    }
  }

  failuresFor(name: AppEventName): readonly unknown[] {
    return this.failures.filter((failure) => failure.event === name).map((failure) => failure.error);
  }
}

export function createEventBus(): EventBus {
  return new EventBus();
}