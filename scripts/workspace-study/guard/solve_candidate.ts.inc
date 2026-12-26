// Evaluated only in disposable M-Q2 copies. A pending preparation can be superseded.
let cancelPendingSolve: (() => void) | undefined;

function sameExcept(a: object, b: object, ignored: string): boolean {
  if (a === b) return true;
  const keys = Object.keys(a).filter(k => k !== ignored);
  return keys.length === Object.keys(b).filter(k => k !== ignored).length &&
    keys.every(k => Object.hasOwn(b, k) && Object.is(Reflect.get(a, k), Reflect.get(b, k)));
}

export async function solveNow() {
  const s = get();
  if (!s.selection || !s.engineSession || s.developing || s.batchExporting || s.externalEditConflict ||
      s.redecoding || s.stalePacks.length || s.hostState.phase !== 'ready') return;
  cancelPendingSolve?.();
  const generation = frameOpen.current;
  const refs = profileRefs(s.sidecar);
  const key = profileRefKey(refs);
  const solving = t('session.solving');
  let previous = s.status;
  let busy = false;
  let outdated = false;
  let finished = false;

  function finish() {
    if (finished) return;
    finished = true;
    unsubscribe();
    if (cancelPendingSolve !== finish) return;
    cancelPendingSolve = undefined;
    const now = get();
    if (!busy || !now.developing || now.selection !== s.selection ||
        (now.engineSession !== null && now.engineSession !== s.engineSession)) return;
    set(now.status === solving ? { developing: false, status: previous } : { developing: false });
  }

  // Observe transitions, including away/back and edit/undo. A first-save receipt is metadata.
  const unsubscribe = sessionStore.subscribe((now, prior) => {
    if (finished) return;
    if (now.selection !== s.selection || now.engineSession !== s.engineSession ||
        now.hostState.phase !== 'ready' || now.developing !== busy) {
      finish();
      return;
    }
    if (frameOpen.current !== generation || (refs.length && now.catalog !== prior.catalog) ||
        now.pair !== prior.pair || now.gate !== prior.gate ||
        now.externalEditConflict || now.batchExporting || now.redecoding || now.stalePacks.length ||
        !sameExcept(now.sidecar, prior.sidecar, 'raw') ||
        !sameExcept(now.sidecar.raw, prior.sidecar.raw, '_spkRevision')) {
      outdated = true;
      if (!busy) finish();
    }
  });
  cancelPendingSolve = finish;
  const current = () => !finished && !outdated && cancelPendingSolve === finish &&
    frameOpen.current === generation && get().selection === s.selection &&
    get().engineSession === s.engineSession && get().developing === busy &&
    profileRefKey(profileRefs(get().sidecar)) === key;
  const configured = () => !refs.length || renderSync.configuredProfileRefKey === key;
  try {
    if (!configured()) await requestPrint();
    if (!current() || !configured()) return;
    previous = get().status;
    busy = true;
    set({ developing: true, status: solving });
    if (!current() || !configured()) return;
    await hostPort().solve(s.engineSession, 'both');
    if (!current() || !configured()) return;
    renderSync.sentParams = null;
    setParams((p) => ({ ...p, yFilterShift: 0, mFilterShift: 0 }));
    if (finished) return;
    void requestPrint();
    if (!finished) set({ status: t('session.solved') });
  } catch (e) {
    if (current() && (!busy || configured())) noteError(t('session.process'), e);
  } finally {
    finish();
  }
}
