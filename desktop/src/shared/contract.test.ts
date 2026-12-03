// contract.test.ts — the wire and the document versions, pinned.
//
// A rename in the sidecar, the catalogue or the parameter wire is a contract
// change: old sidecars must still open and the engine must still understand
// the keys. The snapshots here are the review trigger, not decoration.

import { describe, expect, it } from 'vitest';
import { decodeSidecar, encodeSidecar, newSidecar } from './sidecar';
import { decodeCatalog, emptyCatalog, encodeCatalog } from './catalog';
import { fullDelta } from './params';

describe('contract', () => {
  it('keeps the sidecar version and its top-level fields', () => {
    const sidecar = newSidecar();
    expect(sidecar.schemaVersion).toBe(3);
    expect(Object.keys(sidecar).sort()).toMatchSnapshot();
  });

  it('keeps the parameter wire keys', () => {
    expect(Object.keys(fullDelta(newSidecar().params)).sort()).toMatchSnapshot();
  });

  it('preserves unknown sidecar fields for a newer version', () => {
    const raw = { ...encodeSidecar(newSidecar()), futureField: 1 } as Record<string, unknown>;
    const roundTripped = encodeSidecar(decodeSidecar(raw)) as Record<string, unknown>;
    expect(roundTripped.futureField).toBe(1);
  });

  it('keeps the catalogue version, document fields and round trip', () => {
    expect(emptyCatalog().version).toBe(1);
    expect(Object.keys(encodeCatalog(emptyCatalog()) as object).sort()).toMatchSnapshot();
    const catalog = { ...emptyCatalog(), updatedAt: 123 };
    const decoded = decodeCatalog(encodeCatalog(catalog));
    const { updatedAt: _decoded, ...rest } = decoded;
    const { updatedAt: _expected, ...expected } = catalog;
    expect(rest).toEqual(expected);
    // Loading stamps the document: the on-disk value is never trusted as "now".
    expect(decoded.updatedAt).toBeGreaterThan(0);
  });
});