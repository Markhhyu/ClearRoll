import { encodePair } from '@shared/pair';
import { type DecodeSettings, decodeSidecar, encodeSidecar } from '@shared/sidecar';
import { t } from '../i18n';
import { platform } from '../platform';
import { notifyLibraryRecipeSaved } from '../app/libraryActions';
import type { SessionState } from './session';

/** Native sidecar writes return a non-disk writer token when they mint one. */
export function savedSidecarToken(result: unknown): unknown {
  return result && typeof result === 'object' && !Array.isArray(result) && 'token' in result
    ? (result as { token?: unknown }).token
    : undefined;
}

type PersistenceState = Pick<SessionState,
  'sidecar' | 'pair' | 'selection' | 'hello' | 'savedGeometry' | 'lastSavedAt' |
  'savingEdits' | 'externalEditConflict' | 'status' | 'lastError'>;

interface SidecarPersistenceDependencies {
  get(): PersistenceState;
  set(patch: Partial<PersistenceState>): void;
  canSave(state: PersistenceState): boolean;
  pendingPairDecodes: Map<string, DecodeSettings>;
  writePairDecode(path: string, decode: DecodeSettings): Promise<void>;
  noteError(label: string, error: unknown): void;
}

export function createSidecarPersistence({
  get, set, canSave, pendingPairDecodes, writePairDecode, noteError,
}: SidecarPersistenceDependencies) {
  let saveTimer: ReturnType<typeof setTimeout> | null = null;
  let savePending = false;
  let saveRevision = 0;
  let saveTask: Promise<boolean> | null = null;
  let savedDocument: { path: string; content: string } | null = null;
  let savedPair: { path: string; value: string } | null = null;
  let documentEpoch = 0;

  function clearSaveTimer() {
    if (saveTimer) clearTimeout(saveTimer);
    saveTimer = null;
  }

  function scheduleSave() {
    if (!canSave(get())) return;
    savePending = true;
    saveRevision++;
    clearSaveTimer();
    if (get().externalEditConflict) return;
    saveTimer = setTimeout(() => void flushSave(), 500);
  }

  /** All callers wait on the same write, including edits made while it is in flight. */
  function flushSave(): Promise<boolean> {
    if (saveTask) return saveTask;
    if (get().externalEditConflict) return Promise.resolve(false);
    if (!savePending && !pendingPairDecodes.size) return Promise.resolve(true);
    const epochAtStart = documentEpoch;
    saveTask = Promise.resolve().then(async () => {
      set({ savingEdits: true });
      try {
        while (!get().externalEditConflict && (savePending || pendingPairDecodes.size)) {
          clearSaveTimer();
          for (const [path, decode] of [...pendingPairDecodes]) {
            if (get().externalEditConflict) return false;
            await writePairDecode(path, decode);
            if (pendingPairDecodes.get(path) === decode) pendingPairDecodes.delete(path);
          }
          if (get().externalEditConflict) return false;
          const s = get();
          if (!savePending) continue;
          if (!s.selection) return false;
          if (!canSave(s)) {
            savePending = false;
            continue;
          }
          const path = s.selection;
          const revision = saveRevision;
          const epoch = documentEpoch;
          const sameDocument = () => documentEpoch === epoch && get().selection === path;
          const document = encodeSidecar(s.sidecar);
          const saved = await platform().sidecarSave(path, document);
          const token = savedSidecarToken(saved);
          if (token && sameDocument()) {
            const current = get().sidecar;
            set({ sidecar: { ...current, raw: { ...current.raw, _spkRevision: token } } });
          }
          if (sameDocument()) savedDocument = { path, content: sidecarContent(document) };
          if (sameDocument() && s.pair) {
            const pair = encodePair(s.pair), value = JSON.stringify(pair);
            if (savedPair?.path !== path || savedPair.value !== value) {
              await platform().pairSave(path, pair);
              if (sameDocument()) savedPair = { path, value };
            }
          }
          if (sameDocument()) {
            void notifyLibraryRecipeSaved(path, s.sidecar);
            set({ savedGeometry: { ...get().savedGeometry, [path]: s.sidecar.geometry } });
          }
          if (revision === saveRevision) savePending = false;
        }
        if (get().externalEditConflict) return false;
        if (documentEpoch === epochAtStart) set({ lastSavedAt: Date.now() });
        return true;
      } catch (e) {
        if (String(e).includes('EXTERNAL_EDIT_CONFLICT')) markExternalConflict();
        else noteError(t('sidecarPersistence.savingSettings'), e);
        return false;
      }
    }).finally(() => {
      saveTask = null;
      set({ savingEdits: false });
    });
    return saveTask;
  }

  function markExternalConflict() {
    clearSaveTimer();
    const message = t('sidecarPersistence.thisPhotoWasEditedExternallyYourCurrent');
    set({ externalEditConflict: true, status: message, lastError: message });
  }

  return {
    scheduleSave,
    flushSave,
    markExternalConflict,
    get hasPendingDocument() { return savePending; },
    get hasPendingWrites() { return savePending || pendingPairDecodes.size > 0 || saveTask !== null; },
    get activeWrite() { return saveTask; },
    get documentEpoch() { return documentEpoch; },
    discardPendingWrites() {
      clearSaveTimer();
      savePending = false;
      pendingPairDecodes.clear();
    },
    adoptSavedSelection(path: string, raw: unknown, pairDocument: string | null) {
      documentEpoch++;
      savedPair = pairDocument ? { path, value: pairDocument } : null;
      savedDocument = { path, content: sidecarContent(raw) };
      savePending = false;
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
  const value = encodeSidecar(decodeSidecar(raw));
  delete value._spkRevision; delete value.source;
  const sorted = (v: unknown): unknown => Array.isArray(v) ? v.map(sorted) : v && typeof v === 'object'
    ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => a.localeCompare(b)).map(([k, item]) => [k, sorted(item)])) : v;
  return JSON.stringify(sorted(value));
}
