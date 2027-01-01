import { encodePair } from '@shared/pair';
import { type DecodeSettings, decodeSidecar, encodeSidecar as encodeComparable } from '@shared/sidecar';
import { encodeSidecar } from './editorDocument';
import { t } from '../i18n';
import { platform } from '../platform';
import { notifyLibraryRecipeSaved } from '../app/libraryActions';
import type { SessionState } from './session';
import type { createEditorFailures } from './editorFailures';

type PersistenceState = Pick<SessionState,
  'sidecar' | 'pair' | 'selection' | 'hello' | 'savedGeometry' | 'lastSavedAt' |
  'savingEdits' | 'externalEditConflict' | 'status' | 'lastError'>;

interface SidecarPersistenceDependencies {
  get(): PersistenceState;
  set(patch: Partial<PersistenceState>): void;
  canSave(state: PersistenceState): boolean;
  pendingPairDecodes: Map<string, DecodeSettings>;
  writePairDecode(path: string, decode: DecodeSettings, current: () => boolean): Promise<void>;
  noteError(label: string, error: unknown): void;
  failures: ReturnType<typeof createEditorFailures>;
}

export function createSidecarPersistence({
  get, set, canSave, pendingPairDecodes, writePairDecode, noteError, failures,
}: SidecarPersistenceDependencies) {
  let saveTimer: ReturnType<typeof setTimeout> | null = null;
  let savePending = false;
  // Review and reload prepare an editable frame. Opening it alone must
  // not persist defaults, metadata or normalizations. A real edit opts in.
  let reviewOnly = false;
  let saveRevision = 0;
  // A pin may be taken while its exact draft is saving. Observe only that
  // revision, without requesting a save or giving the pin a write receipt.
  let pinnedSave: { stamp?: string } | undefined;
  let owner = 0;
  let saveTask: Promise<boolean> | null = null;
  let savedDocument: { path: string; content: string } | null = null;
  let savedPair: { path: string; value: string } | null = null;

  function clearSaveTimer() {
    if (saveTimer) clearTimeout(saveTimer);
    saveTimer = null;
  }

  function scheduleSave() {
    if (!canSave(get())) return;
    reviewOnly = false;
    savePending = true;
    saveRevision++;
    pinnedSave = undefined;
    clearSaveTimer();
    if (!get().externalEditConflict) saveTimer = setTimeout(() => void flushSave(), 500);
    // The top bar reports the current draft, including the debounce window.
    if (get().lastSavedAt !== null) set({ lastSavedAt: null });
  }

  /** All callers wait on the same write, including edits made while it is in flight. */
  function flushSave(): Promise<boolean> {
    if (saveTask) return saveTask;
    if (get().externalEditConflict) return Promise.resolve(false);
    if (!savePending && !pendingPairDecodes.size) return Promise.resolve(true);
    const generation = owner, selection = get().selection;
    const current = () => generation === owner && get().selection === selection && !get().externalEditConflict;
    saveTask = Promise.resolve().then(async () => {
      if (!current()) return false;
      set({ savingEdits: true });
      let writtenRevision: number | undefined;
      try {
        while (current() && (savePending || pendingPairDecodes.size)) {
          clearSaveTimer();
          for (const [path, decode] of [...pendingPairDecodes]) {
            if (!current()) return false;
            await writePairDecode(path, decode, current);
            if (!current()) return false;
            if (pendingPairDecodes.get(path) === decode) pendingPairDecodes.delete(path);
          }
          if (!current()) return false;
          const s = get();
          if (!savePending) continue;
          if (!s.selection) return false;
          if (!canSave(s)) {
            if (failures.has('save')) return false;
            savePending = false;
            continue;
          }
          const path = s.selection;
          const revision = saveRevision;
          const document = encodeSidecar(s.sidecar);
          const saved = await platform().sidecarSave(path, document);
          if (!current()) return false;
          // Advance only this queue's baseline. Edits and undo made during
          // the write must survive; never replace them with the sent draft.
          const advance = (token: unknown) => {
            const live = get().sidecar;
            set({ sidecar: { ...live, raw: { ...live.raw, _spkRevision: token } } });
          };
          if (typeof saved !== 'string') advance(saved.token);
          if (!current()) return false;
          savedDocument = { path, content: sidecarContent(document) };
          if (s.pair) {
            const pair = encodePair(s.pair), value = JSON.stringify(pair);
            if (savedPair?.path !== path || savedPair.value !== value) {
              const confirmed = typeof saved === 'string'
                ? await platform().pairSave(path, pair)
                : await platform().pairSave(path, pair, saved.token);
              if (!current()) return false;
              if (confirmed) advance(confirmed.token);
              if (!current()) return false;
              savedPair = { path, value };
            }
          }
          void notifyLibraryRecipeSaved(path, s.sidecar);
          if (revision === saveRevision) {
            writtenRevision = revision;
            if (pinnedSave && !s.pair && typeof saved !== 'string') {
              const stamp = (saved.token as { stamp?: unknown } | null)?.stamp;
              if (typeof stamp === 'string' && stamp.trim()) pinnedSave.stamp = stamp;
            }
            pinnedSave = undefined;
            savePending = false;
          }
          set({ savedGeometry: { ...get().savedGeometry, [path]: s.sidecar.geometry } });
        }
        if (!current()) return false;
        // A skipped write or a partial pair is not a successful retry. Never
        // clear an unrelated message published while a save was in flight.
        const recovery = writtenRevision === saveRevision ? failures.recover('save', get()) : undefined;
        set({ lastSavedAt: Date.now(), ...recovery });
        return true;
      } catch (e) {
        if (!current()) return false;
        if (String(e).includes('EXTERNAL_EDIT_CONFLICT')) markExternalConflict();
        else noteError(t('sidecarPersistence.savingSettings'), e);
        return false;
      }
    }).finally(() => {
      if (generation !== owner) return;
      saveTask = null;
      set({ savingEdits: false });
    });
    return saveTask;
  }

  function retireOwner() {
    owner++;
    failures.reset();
    pinnedSave = undefined;
    clearSaveTimer();
    savePending = false;
    pendingPairDecodes.clear();
    if (saveTask) {
      saveTask = null;
      set({ savingEdits: false });
    }
  }

  function markExternalConflict() {
    clearSaveTimer();
    const message = t('sidecarPersistence.thisPhotoWasEditedExternallyYourCurrent');
    set({ externalEditConflict: true, lastSavedAt: null, status: message, lastError: message });
  }

  return {
    scheduleSave,
    observePendingSave(): Readonly<{ stamp?: string }> | undefined {
      if (!savePending || get().externalEditConflict) return undefined;
      return pinnedSave ??= {};
    },
    scheduleDerivedSave() { if (!reviewOnly) scheduleSave(); },
    flushSave,
    markExternalConflict,
    get hasPendingWrites() { return savePending || pendingPairDecodes.size > 0 || saveTask !== null; },
    get activeWrite() { return saveTask; },
    discardPendingWrites: retireOwner,
    adoptSavedSelection(path: string, raw: unknown, pairDocument: string | null, review = false) {
      retireOwner();
      reviewOnly = review;
      savedPair = pairDocument ? { path, value: pairDocument } : null;
      savedDocument = { path, content: sidecarContent(raw) };
    },
    clearSavedPair() { savedPair = null; },
    documentContent(path: string) {
      return savedDocument?.path === path ? savedDocument.content : null;
    },
    pairContent(path: string) {
      return savedPair?.path === path ? savedPair.value : null;
    },
  };
}

export function sidecarContent(raw: unknown): string {
  const value = encodeComparable(decodeSidecar(raw));
  delete value._spkRevision; delete value.source;
  const sorted = (v: unknown): unknown => Array.isArray(v) ? v.map(sorted) : v && typeof v === 'object'
    ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => a.localeCompare(b)).map(([k, item]) => [k, sorted(item)])) : v;
  return JSON.stringify(sorted(value));
}
