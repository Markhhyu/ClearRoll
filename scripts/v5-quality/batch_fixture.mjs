// Shared synthetic documents for replay and writer competition.
export const versions = [1, 2];
export const seed = {};
for (const id of 'ABC') {
  const a = id === 'A', b = id === 'B', c = id === 'C';
  const raw = {
    processVersion: 1, state: { processed: {} }, decoder: 'libraw',
    params: { filmStock: 'kodak_vision3_50d', printStock: a ? 'kodak_2393' : 'kodak_2383',
      autoExposure: false, scanFilm: false, digitalIntermediate: false, extendedDynamicRange: false,
      printBrightnessStops: a ? .75 : b ? 1.25 : -.5,
      exposureBaselineEV: b ? -.5 : 0, exposureCompensationEV: b ? .5 : 0,
      yFilterShift: c ? .125 : 0, mFilterShift: c ? -.125 : 0, future: { id } },
    adjustments: { enabled: true, exposure: b ? .25 : 0,
      local: c ? [{ id, kind: 'radial', exposure: .5, cx: .4, cy: .6, radius: .25 }] : [] },
    decode: { whiteBalance: 'Custom', temperature: b ? 6400 : 5500, tint: b ? 3 : 0 },
    geometry: { quarterTurns: a ? 0 : 1 }, unknown: [id, true],
  };
  seed[id] = { versions, photo: id, receipt: id + '-initial', raw };
}
