import type { StoreApi } from 'zustand/vanilla';
import type { Sidecar } from '@shared/sidecar';
import { t } from '../i18n';
import { hostPort } from '../ports/host';
import type { SessionState } from './session';
import { profileRefKey, profileRefs, type RenderSyncState } from './sessionRuntime';

interface SolveDependencies {
  store: StoreApi<SessionState>;
  sync: RenderSyncState;
  requestPrint(): Promise<void>;
  resetFilters(): void;
  noteError(op: string, error: unknown): void;
}

function sameExcept(a: object, b: object, ignored: string) {
  if (a === b) return true;
  const keys = Object.keys(a).filter(k => k !== ignored);
  return keys.length === Object.keys(b).filter(k => k !== ignored).length &&
    keys.every(k => Object.hasOwn(b, k) && Object.is(Reflect.get(a, k), Reflect.get(b, k)));
}

// A save receipt may replace raw metadata without changing the immutable edit.
function sameEdit(a: Sidecar, b: Sidecar) {
  return a === b || (sameExcept(a, b, 'raw') && sameExcept(a.raw, b.raw, '_spkRevision'));
}

function blocked(s: SessionState) {
  return s.batchExporting || s.externalEditConflict || s.redecoding ||
    s.stalePacks.length > 0 || s.hostState.phase !== 'ready';
}

export function createAutoSolve({ store, sync, requestPrint, resetFilters, noteError }: SolveDependencies) {
  let cancel: (() => void) | undefined;

  async function solveNow() {
    const s = store.getState();
    // The button can still be enabled while the first click configures roots.
    // A second click must not cancel that request or start another one.
    if (cancel || !s.selection || !s.engineSession || s.developing || blocked(s)) return;
    const refs = profileRefs(s.sidecar);
    const key = profileRefKey(refs);
    const configured = () => !refs.length || sync.configuredProfileRefKey === key;
    const solving = t('session.solving');
    let status = s.status;
    let busy = false;
    let outdated = false;

    function finish() {
      if (cancel !== finish) return;
      cancel = undefined;
      unsubscribe();
      const now = store.getState();
      if (!busy || !now.developing || now.selection !== s.selection ||
          (now.engineSession !== null && now.engineSession !== s.engineSession)) return;
      store.setState(now.status === solving ? { developing: false, status } : { developing: false });
    }

    // Watch transitions, not just the final values. Undo and host restarts can
    // restore the same recipe or reuse a session number while the RPC is away.
    const unsubscribe = store.subscribe((now, prior) => {
      if (now.selection !== s.selection || now.engineSession !== s.engineSession ||
          now.hostState.phase !== 'ready' || now.developing !== busy) {
        finish();
      } else if (blocked(now) || now.pair !== prior.pair || now.gate !== prior.gate ||
          !sameEdit(now.sidecar, prior.sidecar)) {
        outdated = true;
        if (!busy) finish();
      }
    });
    cancel = finish;
    const current = () => cancel === finish && !outdated;
    try {
      if (!configured()) await requestPrint();
      if (!current() || !configured()) return;
      status = store.getState().status;
      busy = true;
      store.setState({ developing: true, status: solving });
      if (!current() || !configured()) return;
      await hostPort().solve(s.engineSession, 'both');
      if (!current() || !configured()) return;
      sync.sentParams = null;
      resetFilters();
      if (cancel !== finish) return;
      void requestPrint();
      if (cancel === finish) store.setState({ status: t('session.solved') });
    } catch (error) {
      if (current() && (!busy || configured())) noteError(t('session.process'), error);
    } finally {
      finish();
    }
  }
  return { solveNow, cancelSolve: () => cancel?.() };
}
