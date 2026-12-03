import { describe, expect, it } from 'vitest';
import { StockCatalog, type Stock } from './stocks';
import { FILM_PARAMS_DEFAULT } from './params';
import { packRefsFor, missingPackRefs, missingPackRefsFor, packStatus } from './packRefs';
import { decodeSidecar, encodeSidecar, newSidecar, type PackRef } from './sidecar';

const ref: PackRef = { id: 'org.example.portra', version: '1.0.0' };
const packed: Stock = {
  id: 'portra_pack', name: 'Portra 160 pack', stage: 'filming', use: 'still', type: 'negative',
  hasPreviewLUT: false, pack: ref,
};
const paper: Stock = { id: 'kodak_portra_endura', name: 'Endura', stage: 'printing', use: 'still', hasPreviewLUT: false };
const params = { ...FILM_PARAMS_DEFAULT, filmStock: packed.id, printStock: paper.id };

describe('pack references', () => {
  it('records the film pack a stock came from', () => {
    expect(packRefsFor(params, new StockCatalog([packed, paper]))).toEqual({ film: ref });
  });

  it('treats an absent pack or a different version as missing', () => {
    expect(missingPackRefsFor({ film: ref }, params, new StockCatalog([paper]))).toEqual([ref]);
    const older = { ...packed, pack: { id: ref.id, version: '0.9.0' } };
    expect(missingPackRefsFor({ film: ref }, params, new StockCatalog([older, paper]))).toEqual([ref]);
    expect(missingPackRefsFor({ film: ref }, params, new StockCatalog([packed, paper]))).toEqual([]);
  });

  it('reports a different active version as outdated, not missing', () => {
    const older = { ...packed, pack: { id: ref.id, version: '0.9.0' } };
    const sidecar = { ...newSidecar(), params, packs: { film: ref } };
    expect(packStatus(sidecar, new StockCatalog([older, paper]))).toEqual({
      missing: [],
      outdated: [{ ref, available: { id: ref.id, version: '0.9.0' } }],
    });
    expect(packStatus(sidecar, new StockCatalog([packed, paper]))).toEqual({ missing: [], outdated: [] });
    expect(packStatus(sidecar, new StockCatalog([paper])).missing).toEqual([ref]);
  });

  it('keeps the packs object through a sidecar round trip', () => {
    const sidecar = { ...newSidecar(), params, packs: { film: ref } };
    const back = decodeSidecar(encodeSidecar(sidecar));
    expect(back.packs).toEqual({ film: ref });
    expect(missingPackRefs(back, new StockCatalog([paper]))).toEqual([ref]);
    expect(encodeSidecar({ ...sidecar, packs: undefined })).not.toHaveProperty('packs');
  });
});