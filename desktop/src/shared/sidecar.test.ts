import { describe, expect, it } from 'vitest';
import {
  activatePhotoVariant,
  canSaveSidecar,
  capturePhotoSnapshot,
  cloneAsCurrentSchema,
  CURRENT_SCHEMA_VERSION,
  copyPhotoVariant,
  decodeSidecar,
  DEFAULT_PROCESS_VERSION,
  encodeSidecar,
  isFutureSchemaSidecar,
  newSidecar,
  ORIGINAL_VARIANT_ID,
  renderProcessVersion,
  restorePhotoSnapshot,
  sidecarProcessVersion,
} from './sidecar';

// A sidecar as the macOS app writes it (abridged, real key names).
const mac = {
  schemaVersion: 3,
  decoder: 'coreimage',
  decode: { whiteBalance: 'As Shot', temperature: 5500, tint: 0, lensCorrection: false },
  params: {
    filmStock: 'kodak_portra_160',
    printStock: 'kodak_2383',
    exposureCompensationEV: 0.6,
    autoExposureMethod: 'balanced',
    autoExposure: false,
    filmFormatMM: 36,
    filmFrame: '135',
    filmSide: 'short',
    sideLengthMM: 24,
    grainActive: true,
    halationActive: true,
    printBrightnessStops: 0,
    yFilterShift: 0,
    mFilterShift: 0,
    glareActive: true,
    scanFilm: false,
  },
  adjustments: { enabled: true, temperature: 0, tint: 0, exposure: 0.3 },
  geometry: { crop: { x: 0.1, y: 0.1, width: 0.8, height: 0.8 }, angle: -0.5, quarterTurns: 1, flipH: false, flipV: false, aspect: 'r3x2' },
  masks: [{ id: 'kept', kind: 'radial' }],
  heldCrop: { crop: { x: 0, y: 0, width: 1, height: 1 } },
  state: { processed: {} },
  source: { path: '/a/b.NEF', inode: 1, volumeID: 2, size: 3 },
};

describe('sidecar', () => {
  it('distinguishes an unmatched date back from a missing or malformed camera on reload', () => {
    const reload = (dateBack: object) => encodeSidecar(decodeSidecar({ params: { dateBack } }));
    expect(reload({ camera: null, futureFace: ['a'] })).toMatchObject({
      params: { dateBack: { camera: null, futureFace: ['a'] } },
    });
    expect(reload({ camera: '120_645' })).toMatchObject({ params: { dateBack: { camera: '120_645' } } });
    expect(reload({})).toMatchObject({ params: { dateBack: { camera: '135' } } });
    expect(reload({ camera: 42 })).toMatchObject({ params: { dateBack: { camera: '135' } } });
  });

  it('round-trips per-photo film bypass and removes the old true value when switched off', () => {
    expect(newSidecar().noFilm).toBe(false);
    expect(decodeSidecar(mac).noFilm).toBe(false);
    expect(decodeSidecar({ ...mac, noFilm: 'true' }).noFilm).toBe(false);
    const s = decodeSidecar({ ...mac, noFilm: true });
    expect(s.noFilm).toBe(true);
    expect(encodeSidecar(s).noFilm).toBe(true);
    expect(decodeSidecar(JSON.parse(JSON.stringify(encodeSidecar(s)))).noFilm).toBe(true);
    const off = encodeSidecar({ ...s, noFilm: false });
    expect(off).not.toHaveProperty('noFilm');
    expect(decodeSidecar(off).noFilm).toBe(false);
    expect(off.params).toEqual(encodeSidecar(decodeSidecar(mac)).params);
  });
  it('carries the revision of each editing snapshot independently through edits', () => {
    const oldToken = { key: 'D:/owned/a.json', base: 'a'.repeat(64) };
    const old = decodeSidecar({ ...mac, _spkRevision: oldToken });
    const fresh = decodeSidecar({ ...mac, _spkRevision: { ...oldToken, base: 'b'.repeat(64) } });
    const edited = { ...old, adjustments: { ...old.adjustments, exposure: 2 } };
    expect(encodeSidecar(edited)._spkRevision).toEqual(oldToken);
    expect(encodeSidecar(fresh)._spkRevision).not.toEqual(oldToken);
  });
  it('reads the Mac shape and keeps what it does not model', () => {
    const s = decodeSidecar(mac);
    expect(s.params.filmStock).toBe('kodak_portra_160');
    expect(s.params.autoExposure).toBe(false);
    expect(s.geometry.quarterTurns).toBe(1);
    expect(s.state).toBe('processed');
    const out = encodeSidecar(s);
    expect(out.masks).toEqual(mac.masks);
    expect(out.heldCrop).toMatchObject(mac.heldCrop);
    expect(decodeSidecar(out).heldCrop).toEqual(s.heldCrop);
    expect(out.state).toEqual({ processed: {} });
    expect((out.params as Record<string, unknown>).exposureCompensationEV).toBe(0.6);
  });

  it('a legacy `crop` becomes a geometry', () => {
    const s = decodeSidecar({ crop: { x: 0.2, y: 0, width: 0.5, height: 1 } });
    expect(s.geometry.crop.x).toBe(0.2);
    expect('crop' in encodeSidecar(s)).toBe(false);
  });

  it('a new sidecar round-trips', () => {
    const s = newSidecar();
    const back = decodeSidecar(JSON.parse(JSON.stringify(encodeSidecar(s))));
    expect(back.params).toEqual(s.params);
    expect(back.adjustments).toEqual(s.adjustments);
    expect(back.geometry).toEqual({ ...s.geometry });
  });

  it('preserves newer nested parameters through edits, resets and repeated JSON saves', () => {
    const raw = {
      ...mac,
      params: { ...mac.params, futureFilmOption: { mode: 'new', curve: [0, 0.25, 1] },
        effects: { grain: 1.7, highlightHeadroom: 6, futureHalation: { active: true, weights: [1, 2] } },
        sceneLatitude: { highlightPullBack: 2, futureFit: { bounds: [-4, 5] } },
        dateBack: { text: 'old', futureFace: ['a', 'b'] } },
    };
    const original = JSON.stringify(raw);
    let s = decodeSidecar(raw);
    s = { ...s, params: { ...s.params, exposureCompensationEV: -2,
      effects: { ...s.params.effects, grain: 0 }, dateBack: { ...s.params.dateBack, text: '' } } };
    for (let i = 0; i < 3; i++) {
      const out = JSON.parse(JSON.stringify(encodeSidecar(s)));
      expect(out.params).toMatchObject({ exposureCompensationEV: -2,
        futureFilmOption: raw.params.futureFilmOption,
        effects: { grain: 0, highlightHeadroom: 6, futureHalation: raw.params.effects.futureHalation },
        sceneLatitude: { futureFit: raw.params.sceneLatitude.futureFit },
        dateBack: { text: '', futureFace: ['a', 'b'] } });
      s = decodeSidecar(out);
    }
    s = { ...s, params: newSidecar().params };
    expect(encodeSidecar(s).params).toMatchObject({ effects: { grain: 1, futureHalation: raw.params.effects.futureHalation },
      futureFilmOption: raw.params.futureFilmOption });
    expect(JSON.stringify(raw)).toBe(original);
  });

  it('lets current values replace saved false, null and array values without reviving removed state', () => {
    const s = decodeSidecar({ ...mac, params: { ...mac.params, autoExposure: true,
      autoExposureMethod: 'balanced', futureToggle: true, futureCurve: [0, 0.5, 1] },
      geometry: { ...mac.geometry, intendedSize: [400, 300], lockedRatio: 4 / 3 } });
    s.params = { ...s.params, autoExposure: false, autoExposureMethod: null,
      ...{ futureToggle: false, futureCurve: [0, 1] } };
    s.adjustments = newSidecar().adjustments;
    s.geometry = newSidecar().geometry;
    s.heldCrop = null;
    s.solvedEV = null;
    const out = encodeSidecar(s);
    expect(out.params).toMatchObject({ autoExposure: false, autoExposureMethod: null,
      futureToggle: false, futureCurve: [0, 1] });
    // The saved file reads back as the default grade. An empty print-side
    // dodge/burn list is not persisted at all (WP-3E), so the comparison goes
    // through the decode path the application actually uses.
    expect(out.adjustments).not.toHaveProperty('dodgeBurn');
    expect(decodeSidecar(out).adjustments).toEqual(newSidecar().adjustments);
    expect(out.geometry).not.toHaveProperty('intendedSize');
    expect(out.geometry).not.toHaveProperty('lockedRatio');
    expect(out).not.toHaveProperty('heldCrop');
    expect(out).not.toHaveProperty('solvedEV');
  });

  it('preserves unknown nested fields inside decode and adjustments across edits and resets', () => {
    const raw = {
      ...mac,
      decode: { ...mac.decode, futureDcpProfile: 'sony_a7m4_dual.dcp', futureDemosaic: 'rcd' },
      adjustments: {
        ...mac.adjustments,
        futureHsl: { red: { h: 4, s: -8, l: 2 } },
        vignette: { amount: 0.2, midpoint: 45, futureFeather: 0.6 },
      },
    };
    let s = decodeSidecar(raw);
    s = {
      ...s,
      decode: { ...s.decode, temperature: 6200 },
      adjustments: { ...s.adjustments, exposure: 1.25 },
    };
    const out1 = JSON.parse(JSON.stringify(encodeSidecar(s)));
    expect(out1.decode).toMatchObject({
      temperature: 6200,
      futureDcpProfile: 'sony_a7m4_dual.dcp',
      futureDemosaic: 'rcd',
    });
    expect(out1.adjustments).toMatchObject({
      exposure: 1.25,
      futureHsl: { red: { h: 4, s: -8, l: 2 } },
      vignette: { amount: 0.2, midpoint: 45, futureFeather: 0.6 },
    });

    const reset = { ...decodeSidecar(out1), decode: newSidecar().decode, adjustments: newSidecar().adjustments };
    const out2 = JSON.parse(JSON.stringify(encodeSidecar(reset)));
    expect(out2.decode).toMatchObject({ futureDcpProfile: 'sony_a7m4_dual.dcp', futureDemosaic: 'rcd' });
    expect(out2.adjustments).toMatchObject({ futureHsl: { red: { h: 4, s: -8, l: 2 } } });
  });

  it('protects future schemaVersion sidecars read-only and supports explicit copy downgrade', () => {
    const futureRaw = {
      ...mac,
      schemaVersion: CURRENT_SCHEMA_VERSION + 1,
      processVersion: 1,
      futureTopLevel: { flag: true },
      decode: { ...mac.decode, futureDecodeKey: 'keep-me' },
      params: { ...mac.params, futureParamKey: 42 },
      adjustments: { ...mac.adjustments, futureAdjKey: [1, 2, 3] },
    };
    const decoded = decodeSidecar(futureRaw);
    expect(decoded.schemaVersion).toBe(CURRENT_SCHEMA_VERSION + 1);
    expect(decoded.futureSchemaVersion).toBe(CURRENT_SCHEMA_VERSION + 1);
    expect(isFutureSchemaSidecar(decoded)).toBe(true);
    expect(canSaveSidecar(decoded)).toBe(false);
    expect(sidecarProcessVersion(decoded)).toBe(1);

    // Default encode preserves the exact future payload without downgrading schemaVersion.
    const edited = { ...decoded, adjustments: { ...decoded.adjustments, exposure: 99 } };
    const safeOut = encodeSidecar(edited);
    expect(safeOut).toEqual(futureRaw);
    expect(safeOut.schemaVersion).toBe(CURRENT_SCHEMA_VERSION + 1);

    // Explicit copy as current version becomes writable while keeping unknown nested keys.
    const copy = cloneAsCurrentSchema(edited);
    expect(copy.schemaVersion).toBe(CURRENT_SCHEMA_VERSION);
    expect(copy.futureSchemaVersion).toBeUndefined();
    expect(isFutureSchemaSidecar(copy)).toBe(false);
    expect(canSaveSidecar(copy)).toBe(true);
    const copyOut = encodeSidecar(copy);
    expect(copyOut.schemaVersion).toBe(CURRENT_SCHEMA_VERSION);
    expect(copyOut.futureTopLevel).toEqual({ flag: true });
    expect(copyOut.decode).toMatchObject({ futureDecodeKey: 'keep-me' });
    expect(copyOut.params).toMatchObject({ futureParamKey: 42 });
    expect(copyOut.adjustments).toMatchObject({ exposure: 99, futureAdjKey: [1, 2, 3] });
  });

  it('keeps default processVersion omitted on v1 sidecars and round-trips v2+', () => {
    const v1 = newSidecar();
    expect(sidecarProcessVersion(v1)).toBe(DEFAULT_PROCESS_VERSION);
    expect('processVersion' in encodeSidecar(v1)).toBe(false);

    const v2 = { ...v1, processVersion: 2 };
    const encoded = encodeSidecar(v2);
    expect(encoded.processVersion).toBe(2);
    const roundTripped = decodeSidecar(JSON.parse(JSON.stringify(encoded)));
    expect(roundTripped.processVersion).toBe(2);
    expect(sidecarProcessVersion(roundTripped)).toBe(2);
  });

  it('renders and saves PV2 when supported by the selected host', () => {
    const sidecar = decodeSidecar({ processVersion: 2 });
    expect(renderProcessVersion(sidecar, [1, 2])).toBe(2);
    expect(canSaveSidecar(sidecar, [1, 2])).toBe(true);
    expect(() => renderProcessVersion(sidecar, [1])).toThrow(/process version/);
    expect(canSaveSidecar(sidecar, [1])).toBe(false);
  });

  it('renders and saves legacy sidecars but refuses unsupported or malformed process versions', () => {
    for (const raw of [{}, { processVersion: 1 }]) {
      const sidecar = decodeSidecar(raw);
      expect(renderProcessVersion(sidecar)).toBe(1);
      expect(canSaveSidecar(sidecar)).toBe(true);
    }
    for (const processVersion of [99, 0, 1.5, '1', null]) {
      const sidecar = decodeSidecar({ processVersion });
      expect(() => renderProcessVersion(sidecar)).toThrow(/process version/);
      expect(canSaveSidecar(sidecar)).toBe(false);
    }
  });

  it('round-trips per-photo instant overrides, clamps ranges, and deletes cleanly when cleared', () => {
    const s = decodeSidecar({
      ...mac,
      instant: {
        cardVisible: false,
        captionEnabled: true,
        captionText: 'Kyoto 2026',
        captionFields: { date: true, iso: false, dateStyle: 'dot' },
        development: 1.5,
        gloss: -0.25,
      },
    });
    expect(s.instant).toEqual({
      cardVisible: false,
      captionEnabled: true,
      captionText: 'Kyoto 2026',
      captionFields: { date: true, iso: false, dateStyle: 'dot' },
      development: 1,
      gloss: 0,
    });
    const encoded = encodeSidecar(s);
    expect(encoded.instant).toEqual(s.instant);
    expect(decodeSidecar(JSON.parse(JSON.stringify(encoded))).instant).toEqual(s.instant);

    const cleared = encodeSidecar({ ...s, instant: undefined });
    expect('instant' in cleared).toBe(false);
  });

  it('round-trips separate virtual recipes and keeps top-level edits from older builds', () => {
    const legacy = decodeSidecar({ ...mac,
      source: { path: 'roll/photo.ARW' }, _spkRevision: 'file-revision',
      decode: { ...mac.decode, carriedSetting: 42 },
      instant: { captionText: 'Original print' },
    });
    expect(legacy.document).toBeUndefined();
    const bright = copyPhotoVariant(legacy, 'bright', 'Bright print');
    bright.adjustments = { ...bright.adjustments, exposure: .5 };
    bright.instant = { captionText: 'Bright caption' };
    const dark = copyPhotoVariant(bright, 'dark', 'Dark print');
    dark.adjustments = { ...dark.adjustments, exposure: -.5 };
    dark.instant = undefined;
    const encoded = encodeSidecar(dark);
    const variants = encoded.variants as { id: string; recipe: Record<string, unknown> }[];
    for (const variant of variants) {
      expect(variant.recipe).not.toHaveProperty('source');
      expect(variant.recipe).not.toHaveProperty('_spkRevision');
      expect(variant.recipe).not.toHaveProperty('variants');
    }
    // An older desktop still writes the active recipe to the familiar fields.
    encoded.adjustments = { ...dark.adjustments, exposure: -.75 };
    const reopened = decodeSidecar(encoded);
    expect(reopened.document?.activeVariantId).toBe('dark');
    expect(reopened.adjustments.exposure).toBe(-.75);
    const original = activatePhotoVariant(reopened, ORIGINAL_VARIANT_ID)!;
    expect(original.adjustments).toEqual(legacy.adjustments);
    expect(original.instant?.captionText).toBe('Original print');
    const liveBright = activatePhotoVariant(original, 'bright')!;
    expect(liveBright.adjustments.exposure).toBe(.5);
    expect(liveBright.instant?.captionText).toBe('Bright caption');
    const liveDark = activatePhotoVariant(liveBright, 'dark')!;
    expect(liveDark.adjustments.exposure).toBe(-.75);
    expect(liveDark.instant).toBeUndefined();
    const saved = encodeSidecar(liveDark);
    expect(saved).toMatchObject({ source: { path: 'roll/photo.ARW' }, _spkRevision: 'file-revision',
      decode: { carriedSetting: 42 }, activeVariantId: 'dark' });
    expect(decodeSidecar(saved).document?.variants).toHaveLength(3);
  });

  it('preserves named snapshots and opaque records when the working recipe changes', () => {
    const opaqueVariant = { id: 'external', contents: { future: true } };
    const opaqueSnapshot = { id: 'external-snapshot', variantId: 'external', payload: { revision: 7 } };
    const legacy = decodeSidecar({ ...mac, variants: [opaqueVariant], snapshots: [opaqueSnapshot],
      processVersion: 2, border: 'black', instant: { captionText: 'Approved' },
      decode: { ...mac.decode, opaqueOption: 'keep' },
    });
    const when = '2026-12-11T00:00:00.000Z';
    const saved = capturePhotoSnapshot(legacy, 'proof', 'Approved proof', when);
    const edited = { ...saved, processVersion: 1, border: 'auto', instant: undefined,
      adjustments: { ...legacy.adjustments, exposure: 1 } };
    const copied = copyPhotoVariant(edited, 'branch', 'Second print');
    const reopened = decodeSidecar(encodeSidecar(copied));
    expect(reopened.document?.snapshots[0]).toMatchObject({ name: 'Approved proof', variantId: ORIGINAL_VARIANT_ID, createdAt: when });
    const restored = restorePhotoSnapshot(reopened, 'proof')!;
    expect(restored.document?.activeVariantId).toBe(ORIGINAL_VARIANT_ID);
    expect(restored.adjustments).toEqual(legacy.adjustments);
    expect(restored.processVersion).toBe(2);
    expect(restored.border).toBe('black');
    expect(restored.instant?.captionText).toBe('Approved');
    expect(restored.raw.decode).toMatchObject({ opaqueOption: 'keep' });
    const encoded = encodeSidecar(restored);
    expect(encoded.variants).toContainEqual(opaqueVariant);
    expect(encoded.snapshots).toContainEqual(opaqueSnapshot);
    expect(activatePhotoVariant(restored, 'branch')?.adjustments.exposure).toBe(1);
  });

  // WP-3I §2.1: the lens group (manual pick, sub-switches, DNG opcodes) is an
  // explicit opt-in, so a sidecar that predates it — or one this build never
  // touched — must read and write exactly the same `decode` object as HEAD.
  describe('the WP-3I lens group is opt-in', () => {
    it('writes no lens key for a sidecar this build never touched', () => {
      const encoded = encodeSidecar(newSidecar());
      expect(encoded.decode).toEqual({ whiteBalance: 'As Shot', temperature: 5500, tint: 0, lensCorrection: false });
    });

    it('reads an older sidecar back with the same decode shape', () => {
      const decoded = decodeSidecar(mac);
      expect(decoded.decode).toEqual(mac.decode);
      expect(encodeSidecar(decoded).decode).toEqual(mac.decode);
    });

    it('round-trips a manual pick, the switched-off corrections and the opcode opt-in', () => {
      const raw = {
        ...mac,
        decode: {
          ...mac.decode,
          lensEffects: { distortion: false, tca: true, vignetting: false },
          lensSelection: { camera: ' ILCE-7M4 ', lens: ' FE 50mm f/2.5 G ', focalMm: 50, aperture: 2.5 },
          lensOpcodes: 'apply',
        },
      };
      const decoded = decodeSidecar(raw);
      // Only the off switches are stored: `tca: true` is what absence already means.
      expect(decoded.decode.lensEffects).toEqual({ distortion: false, vignetting: false });
      expect(decoded.decode.lensSelection).toEqual({ camera: 'ILCE-7M4', lens: 'FE 50mm f/2.5 G', focalMm: 50, aperture: 2.5 });
      expect(decoded.decode.lensOpcodes).toBe('apply');
      const encoded = encodeSidecar(decoded);
      // Names are trimmed on the way in: the host matches Lensfun strings exactly.
      expect(encoded.decode).toMatchObject({ ...raw.decode, lensSelection: {
        camera: 'ILCE-7M4', lens: 'FE 50mm f/2.5 G', focalMm: 50, aperture: 2.5 } });
      expect(decodeSidecar(JSON.parse(JSON.stringify(encoded))).decode).toEqual(decoded.decode);
    });

    it('refuses malformed lens values instead of forwarding them to the host', () => {
      const decoded = decodeSidecar({ ...mac, decode: {
        ...mac.decode,
        lensEffects: { distortion: 'no', tca: false, sharpness: false },
        lensSelection: { lens: '   ', camera: 7, focalMm: -3, aperture: Number.NaN },
        lensOpcodes: 'apply-all',
      } });
      expect(decoded.decode.lensEffects).toEqual({ tca: false });
      expect(decoded.decode.lensSelection).toBeUndefined();
      expect(decoded.decode.lensOpcodes).toBeUndefined();
      expect(encodeSidecar(decoded).decode).not.toHaveProperty('lensSelection');
      expect(encodeSidecar(decoded).decode).not.toHaveProperty('lensOpcodes');
    });

    it('drops the lens keys again when the switches go back to their defaults', () => {
      const raw = { ...mac, decode: { ...mac.decode,
        lensEffects: { distortion: false }, lensSelection: { lens: 'FE 50mm f/2.5 G' }, lensOpcodes: 'apply' } };
      const reset = { ...decodeSidecar(raw), decode: newSidecar().decode };
      const encoded = encodeSidecar(reset);
      expect(encoded.decode).not.toHaveProperty('lensEffects');
      expect(encoded.decode).not.toHaveProperty('lensSelection');
      expect(encoded.decode).not.toHaveProperty('lensOpcodes');
    });

    it('keeps unknown sub-keys inside lensEffects and the rest of the decode', () => {
      const raw = { ...mac, decode: { ...mac.decode,
        lensEffects: { tca: false, futureSharpness: 0.4 }, lensSelection: { lens: 'L', futureSerial: '1234' },
        futureDcpProfile: 'sony.dcp' } };
      const edited = { ...decodeSidecar(raw), decode: { ...decodeSidecar(raw).decode, temperature: 6400 } };
      const encoded = encodeSidecar(edited);
      expect(encoded.decode).toMatchObject({
        temperature: 6400,
        futureDcpProfile: 'sony.dcp',
        lensEffects: { tca: false, futureSharpness: 0.4 },
      });
    });
  });

  // WP-3I §2.1-1/2: the dual-illuminant matrix switch and a `.dcp` path are opt-in too.
  describe('the WP-3I colour calibration is opt-in', () => {
    it('writes neither key for a sidecar this build never touched', () => {
      const encoded = encodeSidecar(newSidecar());
      expect(encoded.decode).not.toHaveProperty('colorCalibration');
      expect(encoded.decode).not.toHaveProperty('cameraProfile');
      expect(encodeSidecar(decodeSidecar(mac)).decode).toEqual(mac.decode);
    });

    it('round-trips dng-dual and both profile sources', () => {
      const decoded = decodeSidecar({ ...mac, decode: {
        ...mac.decode, colorCalibration: 'dng-dual',
        cameraProfile: { source: 'file', path: '  C:/profiles/a7m4.dcp  ' },
      } });
      expect(decoded.decode.colorCalibration).toBe('dng-dual');
      expect(decoded.decode.cameraProfile).toEqual({ source: 'file', path: 'C:/profiles/a7m4.dcp' });
      const encoded = encodeSidecar(decoded);
      expect(encoded.decode).toMatchObject({ colorCalibration: 'dng-dual',
        cameraProfile: { source: 'file', path: 'C:/profiles/a7m4.dcp' } });
      expect(decodeSidecar(JSON.parse(JSON.stringify(encoded))).decode).toEqual(decoded.decode);

      const embedded = decodeSidecar({ ...mac, decode: { ...mac.decode, cameraProfile: { source: 'embedded' } } });
      expect(embedded.decode.cameraProfile).toEqual({ source: 'embedded' });
      expect(encodeSidecar(embedded).decode).toMatchObject({ cameraProfile: { source: 'embedded' } });
    });

    it('never stores the default mode or a profile without a usable source', () => {
      for (const decode of [
        { ...mac.decode, colorCalibration: 'decoder', cameraProfile: { source: 'file', path: '' } },
        { ...mac.decode, colorCalibration: 'dng', cameraProfile: { source: 'file', path: '   ' } },
        { ...mac.decode, colorCalibration: 2, cameraProfile: { source: 'dng' } },
        { ...mac.decode, colorCalibration: 2, cameraProfile: { path: 'C:/a.dcp' } },
        { ...mac.decode, colorCalibration: 2, cameraProfile: 'C:/a.dcp' },
      ]) {
        const decoded = decodeSidecar({ ...mac, decode });
        expect(decoded.decode).not.toHaveProperty('colorCalibration');
        expect(decoded.decode).not.toHaveProperty('cameraProfile');
        const encoded = encodeSidecar(decoded);
        expect(encoded.decode).not.toHaveProperty('colorCalibration');
        expect(encoded.decode).not.toHaveProperty('cameraProfile');
      }
    });

    it('deletes both keys when the switches go back to their defaults', () => {
      const raw = { ...mac, decode: { ...mac.decode, colorCalibration: 'dng-dual', cameraProfile: 'C:/a.dcp' } };
      const reset = { ...decodeSidecar(raw), decode: newSidecar().decode };
      const encoded = encodeSidecar(reset);
      expect(encoded.decode).not.toHaveProperty('colorCalibration');
      expect(encoded.decode).not.toHaveProperty('cameraProfile');
    });
  });

  it('leaves frozen recipes intact when saving an unrelated exposure edit', () => {
    const lut = { id: 'org.example.print', version: '2.0.0' };
    const frozen = {
      processVersion: 2, adjustments: {
        lookLut: { ...lut, strength: 0 }, local: [{ kind: 'future-mask', weights: [1, 3] }],
      },
      packs: { lut, custom: { id: 'org.example.grain', version: '1.0.0' } },
      retouch: [{ kind: 'future-tool', settings: [1, 2] }],
      geometry: { futureCrop: 0.3 }, state: 'processed',
    };
    const inactive = { id: 'dark', name: 'Dark', recipe: frozen, tag: 7 };
    const snapshot = { id: 'proof', name: 'Proof', variantId: 'edit', createdAt: '2026-12-10T00:00:00Z', recipe: frozen };
    const photo = decodeSidecar(structuredClone({
      activeVariantId: 'edit', variants: [{ id: 'edit', recipe: {} }, inactive], snapshots: [snapshot],
    }));
    photo.adjustments = { ...photo.adjustments, exposure: 0.75 };
    const saved = JSON.parse(JSON.stringify(encodeSidecar(photo)));
    expect(saved.variants[0].recipe.adjustments.exposure).toBe(0.75);
    expect(saved.variants[1]).toEqual(inactive);
    expect(saved.snapshots).toEqual([snapshot]);
  });

  it('keeps file identity, nested documents and LUT payloads out of saved recipes', () => {
    const lut = { id: 'org.example.print', version: '2.0.0' };
    const lookLut = { ...lut, strength: 37 };
    const recipe = {
      processVersion: 2, source: { path: 'obsolete.ARW' }, _spkRevision: 'other',
      activeVariantId: 'nested', variants: [], snapshots: [],
      adjustments: { lookLut: { ...lookLut, rgb: [1, 2, 3] } },
      packs: { lut: { ...lut, path: 'not-a-pin.cube' } },
    };
    const photo = decodeSidecar({
      variants: [{ id: 'work', recipe: {} }, { id: 'other', recipe }],
      snapshots: [{ id: 'saved', variantId: 'work', createdAt: '2026-12-10T00:00:00Z', recipe }],
    });
    const saved = JSON.parse(JSON.stringify(encodeSidecar(photo)));
    for (const row of [saved.variants[1], saved.snapshots[0]]) {
      expect(row.recipe).toEqual({ processVersion: 2, adjustments: { lookLut }, packs: { lut } });
    }
    expect(recipe.adjustments.lookLut.rgb).toEqual([1, 2, 3]);
  });

  it('does not normalize a future or invalid process in an inactive copy or snapshot', () => {
    for (const processVersion of [99, '2', null]) {
      const recipe = { processVersion, adjustments: { exposure: 12, local: [{ kind: 'new' }] } };
      const photo = decodeSidecar({
        variants: [{ id: 'edit', recipe: {} }, { id: 'other', recipe }],
        snapshots: [{ id: 'proof', variantId: 'edit', createdAt: '2026-12-10T00:00:00Z', recipe }],
      });
      const saved = encodeSidecar(photo);
      expect(saved.variants).toMatchObject([{ id: 'edit' }, { id: 'other', recipe }]);
      const reopened = decodeSidecar(saved);
      expect(canSaveSidecar(activatePhotoVariant(reopened, 'other')!)).toBe(false);
      expect(canSaveSidecar(restorePhotoSnapshot(reopened, 'proof')!)).toBe(false);
    }
  });

  it('preserves opaque and duplicate row positions when appending a snapshot and a copy', () => {
    const opaque = { id: 'copy', recipe: false };
    const duplicate = { id: 'copy', recipe: { opaque: 1 } };
    const snapshot = { id: 'proof', name: 'Proof', variantId: 'copy', createdAt: '2026-12-10T00:00:00Z', recipe: {} };
    const rows = [null, snapshot, { ...snapshot, note: 'duplicate' }];
    const photo = decodeSidecar({
      variants: [opaque, { id: 'copy', recipe: {} }, null, duplicate], snapshots: structuredClone(rows),
    });
    const withSnapshot = capturePhotoSnapshot(photo, 'later', 'Later', '2026-12-11T00:00:00Z');
    const saved = encodeSidecar(copyPhotoVariant(withSnapshot, 'next', 'Next'));
    expect(saved.variants).toMatchObject([opaque, { id: 'copy' }, null, duplicate, { id: 'next' }]);
    expect(saved.snapshots).toMatchObject([...rows, { id: 'later' }]);
    expect(decodeSidecar(saved).document?.snapshots.map((s) => s.id)).toEqual(['proof', 'later']);
  });

  it('stores new edits when leaving a loaded copy and restoring a frozen snapshot', () => {
    const snapshot = { id: 'proof', name: 'Proof', variantId: 'b', createdAt: '2026-12-10T00:00:00Z',
      recipe: { adjustments: { exposure: -0.5 } } };
    const photo = decodeSidecar({
      variants: [{ id: 'a', recipe: {} }, { id: 'b', recipe: {} }], snapshots: [snapshot],
    });
    photo.adjustments = { ...photo.adjustments, exposure: 1 };
    const restored = restorePhotoSnapshot(photo, 'proof')!;
    const next = activatePhotoVariant(restored, 'a')!;
    const saved = encodeSidecar(next);
    expect(saved.variants).toMatchObject([
      { id: 'a', recipe: { adjustments: { exposure: 1 } } },
      { id: 'b', recipe: { adjustments: { exposure: -0.5 } } },
    ]);
    expect(saved.snapshots).toEqual([snapshot]);
  });
});
