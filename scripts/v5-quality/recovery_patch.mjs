// Scratch copy only. All success bookkeeping still runs through the pinned
// queue, with one coherent (snapshot, revision, document, token) tuple.
import assert from 'node:assert/strict';

export function candidate(source) {
  function replace(from, to) {
    assert.equal(source.split(from).length, 2, 'queue source drift');
    source = source.replace(from, to);
  }
  for (const name of ['s = get()', 'revision = saveRevision', 'document = encodeSidecar(s.sidecar)']) {
    replace('const ' + name, 'let ' + name);
  }
  replace('const saved = await platform().sidecarSave(path, document);', `let saved;
          try {
            saved = await platform().sidecarSave(path, document);
            if (current() && !s.pair && !get().pair && !pendingPairDecodes.size &&
                typeof saved !== 'string' && !await platform().isCurrent(path, saved, document, revision)) {
              throw Object.assign(Error('EXTERNAL_EDIT_CONFLICT'), { code: 'RECHECK' });
            }
          } catch (error) {
            if (!current() || error?.code !== 'RECHECK' || s.pair || get().pair ||
                pendingPairDecodes.size || !savePending) throw error;
            const live = get(), seen = saveRevision;
            const proposed = encodeSidecar(live.sidecar);
            const frozen = JSON.stringify(proposed);
            const evidence = await platform().resolveSave(path, document, revision, proposed, seen);
            if (!current()) return false;
            if (!evidence?.token || !savePending || seen !== saveRevision || get().pair ||
                pendingPairDecodes.size || !canSave(get()) ||
                frozen !== JSON.stringify(encodeSidecar(get().sidecar))) throw error;
            s = live;
            revision = seen;
            document = proposed;
            saved = evidence;
          }`);
  return source;
}
