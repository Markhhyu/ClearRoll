import { describe, expect, it, vi } from 'vitest';
import pkg from '../package.json';
import { newSidecar } from '../src/shared/sidecar';
import { StockCatalog } from '../src/shared/stocks';
import { createDodgeBurnLayer, createLocalAdjustment, createMaskComponent, DODGE_BURN_MAX_LAYERS } from '../src/shared/localAdjust';
import { parse } from './cli';
import { Refused, document, fields, merge, validate } from './schema';
import { checkTool, instructions, mcp, promptTemplate, tools } from './tools';
import { RENDER_PREFERENCES_DEFAULT, renderPreferences } from '../src/shared/renderPreferences';

const catalog = new StockCatalog([
  { id: 'film', name: 'Film', stage: 'filming', use: 'still', hasPreviewLUT: false },
  { id: 'paper', name: 'Paper', stage: 'printing', use: 'still', hasPreviewLUT: false },
]);

const EXPECTED_READ_ONLY = new Set([
  'params.filmFormatMM',
  'params.decodeCurveText',
  'params.placementIsRight',
  'params.pairSplit',
  'params.filmEdge.framing',
  'params.filmEdge.pair',
  'params.filmEdge.seeded',
  'params.dateBack.text',
  'params.dateBack.textB',
  'params.dateBack.dataText',
  'params.dateBack.customText',
  'params.dateBack.camera',
  'params.dateBack.framing',
  'params.dateBack.frameScale',
  'geometry.lockedRatio',
  'geometry.intendedSize',
]);

describe('Agent edit contract', () => {
  it('lists every stored leaf and keeps anti-drift alignment with FilmParams & Sidecar', () => {
    const schemaFields = fields(catalog);
    const byPath = new Map(schemaFields.map((f) => [f.path, f]));

    function walk(v: unknown, p: string) {
      if (byPath.has(p)) {
        const f = byPath.get(p)!;
        const isExpectedRo =
          p.startsWith('params.sceneLatitude') ||
          p.startsWith('params.contrastMask') ||
          EXPECTED_READ_ONLY.has(p);
        expect(Boolean(f.readOnly), `${p} readOnly mismatch`).toBe(isExpectedRo);
        return;
      }
      if (v && typeof v === 'object' && !Array.isArray(v)) {
        for (const [k, x] of Object.entries(v)) walk(x, p ? `${p}.${k}` : k);
      } else {
        throw new Error('Missing schema: ' + p);
      }
    }

    walk(document(newSidecar()), '');
    expect(byPath.get('params.sceneLatitude.active')?.readOnly).toContain('Fit');
    expect(byPath.get('params.contrastMask.active')?.readOnly).toContain('withdrawn');
    expect(byPath.get('adjustments.local')?.readOnly).toBeUndefined();
    expect(byPath.get('noFilm')?.readOnly).toBeUndefined();
    expect(byPath.get('border')?.readOnly).toBeUndefined();
  });

  it('validates the entire merge patch before mutation, preserving unknown stored sidecar data', () => {
    const original = document(newSidecar());
    const before = structuredClone(original);
    const patch = {
      noFilm: true,
      params: {
        filmStock: 'film',
        cameraFilter: 'w25',
        enlargerLensBlur: 2.5,
        enlargerDichroics: 'durst_digital_light',
        paperSurface: 'baryta',
        glareModel: 'veiling_psf',
        printGrainAmount: 1.0,
        halationBaseMaterial: 'pet',
        enlargerCallierQ: 1.35,
        bwSilverTone: 'warm_chlorobromide',
        cameraSsfProfile: 'sony_a7m4',
        fujiFourthLayer: 'on',
        grainModel: 'boolean_disc',
        scannerModel: 'frontier_sp3000',
        development: { active: true, pushStops: 1.5, trixD76Minutes: 10 },
        diffusionFilter: { active: true, family: 'black_pro_mist', strength: 0.5 },
        lensCharacter: { active: true, fieldCurvatureUm: 40, locaSign: 'green' },
        effects: { couplers: 1.5 },
      },
      adjustments: {
        exposure: 0.3,
        local: [
          {
            id: 'local-1',
            kind: 'radial',
            x0: 0.5,
            y0: 0,
            x1: 0.5,
            y1: 1,
            cx: 0.5,
            cy: 0.5,
            radius: 0.3,
            feather: 0.35,
            invert: false,
            exposure: 1,
            contrast: 0,
            saturation: 0,
            temperature: 0,
            tint: 0,
            highlights: 0,
            shadows: 0,
          },
        ],
      },
    };
    const leaves = validate(patch, catalog);
    expect(leaves).toContain('params.enlargerLensBlur');
    expect(leaves).toContain('params.enlargerDichroics');
    expect(leaves).toContain('params.paperSurface');
    expect(leaves).toContain('params.glareModel');
    expect(leaves).toContain('params.printGrainAmount');
    expect(leaves).toContain('params.halationBaseMaterial');
    expect(leaves).toContain('params.enlargerCallierQ');
    expect(leaves).toContain('params.bwSilverTone');
    expect(leaves).toContain('params.cameraSsfProfile');
    expect(leaves).toContain('params.fujiFourthLayer');
    expect(leaves).toContain('params.grainModel');
    expect(leaves).toContain('params.development.pushStops');
    expect(leaves).toContain('adjustments.local');
    const merged = merge(original, patch);
    expect(merged.adjustments.exposure).toBe(0.3);
    expect(merged.params.grainActive).toBe(original.params.grainActive);
    expect(merged.noFilm).toBe(true);
    expect(original).toEqual(before);

    for (const bad of [
      { params: { unknown: true } },
      { params: { effects: { couplers: 1.6 } } },
      { params: { enlargerDichroics: 'invalid_head' } },
      { params: { paperSurface: 'velvet' } },
      { params: { glareModel: 'magic' } },
      { params: { printGrainAmount: 3.0 } },
      { params: { halationBaseMaterial: 'glass' } },
      { params: { development: { trixD76Minutes: 7 } } },
      { params: { printStock: 'film' } },
      { params: { filmFormatMM: 36 } },
      { params: { sceneLatitude: { active: true } } },
      { adjustments: { local: [{ id: '', kind: 'radial' }] } },
      { adjustments: { curves: { parametric: { highlights: 101 } } } },
      { geometry: null },
      { decode: { temperature: 50000 } },
      { adjustments: { exposure: Infinity } },
      JSON.parse('{"params":{"__proto__":{}}}'),
    ]) {
      expect(() => validate(bad, catalog)).toThrow(Refused);
    }
  });

  it('rejects malformed curves and accepts UI boundary values, never clamps', () => {
    expect(() => validate({ adjustments: { curves: { rgb: { points: [[0, 0], [0.5, 0.8], [1, 1]] } } } }, catalog)).not.toThrow();
    expect(() => validate({ params: { decodeCurve: { rgb: { points: [[0, 0], [0.5, 0.7], [1, 1]] } } } }, catalog)).not.toThrow();
    for (const points of [
      [[0, 0], [0, 1], [1, 1]],
      [[0.1, 0], [1, 1]],
      [[0, 0], [1, 1.1]],
      [[0, 0], [0.5, 0.4], [0.4, 0.5], [1, 1]],
    ]) {
      expect(() => validate({ adjustments: { curves: { rgb: { points } } } }, catalog)).toThrow();
    }
    expect(() =>
      validate(
        {
          params: {
            filmEdge: { cameraSeed: 2147483647, frameNumber: 99, gate: 'kicked', fog: 4 },
            dateBack: { face: 'dots', placement: 'rebate', size: 0.4, brightnessEV: -2 },
          },
        },
        catalog,
      ),
    ).not.toThrow();
    expect(() =>
      validate({ adjustments: { curves: { rgb: { points: Array.from({ length: 257 }, (_, i) => [i / 256, i / 256]) } } } }, catalog),
    ).toThrow('2–256');
  });

  it('accepts local clarity at UI limits and refuses out-of-range values', () => {
    const layer = createLocalAdjustment('linear');
    const patch = (clarity: unknown) => ({ adjustments: { local: [{ ...layer, clarity }] } });
    for (const amount of [-100, 0, 100]) expect(validate(patch(amount), catalog)).toContain('adjustments.local');
    for (const bad of [-101, 101, null]) expect(() => validate(patch(bad), catalog)).toThrow(Refused);
  });

  it('validates local ranges, refined subjects and fine brush strokes on both mask arrays', () => {
    const stroke = { points: [[0, 1]], radius: 0.0005, feather: 0.01, erase: true };
    const shape = { ...createMaskComponent('brush', 'subtract'), strokes: [stroke] };
    const local = {
      ...createLocalAdjustment('subject'), opacity: 0.5, grayscale: 20, colorHue: 345, colorTolerance: 20,
      colorSaturation: 0.7, lumaLow: -0.5, lumaHigh: 1.5, lumaFeather: 0.1, brushRadius: 0.0005,
      brushFeather: 0.05, brushErase: true, strokes: [stroke], angle: 45, enabled: false, name: 'Sky',
    };
    const print = { ...createDodgeBurnLayer('brush'), radius: 0.0005, strokes: [stroke], ev: 1 };
    for (const [key, layer] of Object.entries({ local, dodgeBurn: print })) {
      const patch = (components: unknown) => ({ adjustments: { [key]: [{ ...layer, components }] } });
      expect(validate(patch([shape, createMaskComponent('linear', 'union')]), catalog)).toHaveLength(1);
      for (const bad of [
        [shape, shape, shape, shape, shape], [{ ...shape, op: 'xor' }], [{ ...shape, components: [] }],
        [{ ...shape, strokes: [{ ...stroke, points: [[0, 2]] }] }], [{ ...shape, ev: 1 }],
        [{ ...shape, strokes: [{ ...stroke, points: [[1]] }] }], [{ ...shape, strokes: [{ ...stroke, erase: 1 }] }],
      ]) expect(() => validate(patch(bad), catalog)).toThrow(Refused);
    }
    for (const bad of [{ opacity: 2 }, { colorHue: 361 }, { lumaFeather: 1 }, { brushRadius: 0 }, { ev: 1 }]) {
      expect(() => validate({ adjustments: { local: [{ ...local, ...bad }] } }, catalog)).toThrow(Refused);
    }
  });

  it('validates print-side dodge/burn layers instead of clamping them', () => {
    const layer = { ...createDodgeBurnLayer('radial'), ev: 1.5 };
    expect(validate({ adjustments: { dodgeBurn: [layer] } }, catalog)).toContain('adjustments.dodgeBurn');
    expect(validate({
      adjustments: { dodgeBurn: [{ ...layer, ev: 0, enabled: false, name: 'Sky' }] },
    }, catalog)).toContain('adjustments.dodgeBurn');
    const merged = merge(document(newSidecar()), { adjustments: { dodgeBurn: [layer] } });
    expect(merged.adjustments.dodgeBurn).toEqual([layer]);
    for (const bad of [
      // The paper exposure limit is the wire's own: the host would refuse it.
      { adjustments: { dodgeBurn: [{ ...layer, ev: 5 }] } },
      // A dodge/burn layer has no grade fields: EV is the only strength.
      { adjustments: { dodgeBurn: [{ ...layer, contrast: 20 }] } },
      { adjustments: { dodgeBurn: [{ ...layer, kind: 'circle' }] } },
      { adjustments: { dodgeBurn: [{ ...layer, id: '' }] } },
      { adjustments: { dodgeBurn: [{ ...layer, feather: 3 }] } },
      { adjustments: { dodgeBurn: [{ ...layer, enabled: 'no' }] } },
      {
        adjustments: {
          dodgeBurn: Array.from({ length: DODGE_BURN_MAX_LAYERS + 1 }, (_, i) => ({ ...layer, id: `dodge-${i}` })),
        },
      },
    ]) {
      expect(() => validate(bad, catalog)).toThrow(Refused);
    }
  });

  it('lets the agent write the WP-3D balance and refuses values outside its range', () => {
    for (const balance of [-100, -40, 0, 37, 100]) {
      expect(validate({ adjustments: { colorBalance: { balance } } }, catalog)).toEqual([
        'adjustments.colorBalance.balance',
      ]);
    }
    for (const balance of [-101, 101, Infinity, '50']) {
      expect(() => validate({ adjustments: { colorBalance: { balance } } }, catalog)).toThrow(
        'adjustments.colorBalance.balance',
      );
    }
    // It is a sibling of the zones, not a fourth zone-shaped object.
    expect(validate({ adjustments: { colorBalance: { shadows: { hue: 210, saturation: 0.2, luminance: -0.1 } } } }, catalog))
      .toHaveLength(3);
  });

  it('describes three independent eight-band HSL arrays in mixer order', () => {
    const byPath = new Map(fields(catalog).map((f) => [f.path, f]));
    const bands = ['red', 'orange', 'yellow', 'green', 'cyan', 'blue', 'purple', 'magenta'];
    for (const channel of ['hue', 'sat', 'lum']) {
      const path = 'adjustments.hsl.' + channel;
      expect(byPath.get(path)).toMatchObject({ type: 'hsl_bands', min: -100, max: 100, bands });
      const values = [-100, -70, -40, 0, 2.5, 30, 75, 100];
      expect(validate({ adjustments: { hsl: { [channel]: values } } }, catalog)).toEqual([path]);
    }
  });

  it('refuses malformed bands without rounding, padding or clamping a patch', () => {
    const valid = Array(8).fill(0);
    for (const bad of [null, 1, { green: 20 }, valid.slice(1), [...valid, 0], new Array(8)]) {
      expect(() => validate({ adjustments: { hsl: { sat: bad } } }, catalog)).toThrow('adjustments.hsl.sat');
    }
    for (const value of [-100.01, 101, '1', null, false, NaN, Infinity]) {
      expect(() => validate({ adjustments: { hsl: { lum: [...valid.slice(1), value] } } }, catalog))
        .toThrow('adjustments.hsl.lum[7]');
    }
    expect(() => validate({ adjustments: { hsl: { lightness: valid } } }, catalog)).toThrow(Refused);
  });

  it('lets the agent write the four parametric tone sliders and refuses values outside -100..100', () => {
    const byPath = new Map(fields(catalog).map((f) => [f.path, f]));
    for (const key of ['highlights', 'lights', 'darks', 'shadows']) {
      const field = byPath.get(`adjustments.curves.parametric.${key}`);
      expect(field).toMatchObject({ type: 'number', min: -100, max: 100 });
      expect(field?.readOnly).toBeUndefined();
    }
    for (const [key, value] of [
      ['highlights', 60],
      ['lights', -20],
      ['darks', 35],
      ['shadows', -100],
    ] as const) {
      expect(validate({ adjustments: { curves: { parametric: { [key]: value } } } }, catalog)).toEqual([
        `adjustments.curves.parametric.${key}`,
      ]);
    }
    // A full record is four leaves, not a read-only derived object.
    expect(
      validate({ adjustments: { curves: { parametric: { highlights: 100, lights: -100, darks: 0, shadows: 0 } } } }, catalog),
    ).toHaveLength(4);
    for (const key of ['highlights', 'lights', 'darks', 'shadows']) {
      for (const bad of [-101, 101, Infinity, '60']) {
        expect(() => validate({ adjustments: { curves: { parametric: { [key]: bad } } } }, catalog)).toThrow(
          `adjustments.curves.parametric.${key}`,
        );
      }
    }
  });

  it('lets the agent opt into the WP-3I lens group and refuses values the host would reject', () => {
    expect(validate({ decode: { lensEffects: { tca: false } } }, catalog)).toEqual(['decode.lensEffects.tca']);
    expect(validate({ decode: { lensOpcodes: 'apply' } }, catalog)).toEqual(['decode.lensOpcodes']);
    expect(validate({ decode: { lensSelection: {
      camera: 'ILCE-7M4', lens: 'FE 50mm f/2.5 G', focalMm: 50, aperture: 2.5,
    } } }, catalog)).toHaveLength(4);
    // §2.1-1/2: the dual-illuminant switch and the `.dcp` path are agent-writable too.
    expect(validate({ decode: { colorCalibration: 'dng-dual' } }, catalog)).toEqual(['decode.colorCalibration']);
    // §2.1-2: the profile is a union, so the agent surface carries both leaves.
    expect(validate({ decode: { cameraProfile: { source: 'embedded' } } }, catalog)).toEqual(['decode.cameraProfile.source']);
    expect(validate({ decode: { cameraProfile: { source: 'file', path: 'C:/profiles/a7m4.dcp' } } }, catalog))
      .toEqual(['decode.cameraProfile.source', 'decode.cameraProfile.path']);
    // An empty name is how the agent clears the pick: it decodes to no selection at all.
    expect(validate({ decode: { lensSelection: { lens: '' } } }, catalog)).toEqual(['decode.lensSelection.lens']);
    for (const bad of [
      { decode: { lensOpcodes: 'ons' } },
      { decode: { colorCalibration: 'dual' } },
      { decode: { cameraProfile: { source: 'dng' } } },
      { decode: { cameraProfile: { source: 'embedded', serial: 'x' } } },
      { decode: { lensEffects: { sharpness: false } } },
      { decode: { lensSelection: { lens: 'L', focalMm: 0 } } },
      { decode: { lensSelection: { lens: 'L', aperture: 1000 } } },
      { decode: { lensSelection: 'FE 50mm f/2.5 G' } },
    ]) {
      expect(() => validate(bad, catalog)).toThrow(Refused);
    }
  });

  it('shares pixel-affecting GUI preferences and refuses malformed saved settings', () => {
    expect(renderPreferences(RENDER_PREFERENCES_DEFAULT)).toEqual({
      recalculateEffectsAfterCrop: false,
      diBlueCompensation: false,
    });
    const value = { recalculateEffectsAfterCrop: true, diBlueCompensation: true };
    expect(renderPreferences(value)).toEqual(value);
    expect(renderPreferences(value)).not.toBe(value);
    for (const invalid of [null, {}, { diBlueCompensation: false }, { ...value, recalculateEffectsAfterCrop: 1 }]) {
      expect(() => renderPreferences(invalid)).toThrow();
    }
  });
});

describe('User CLI/MCP shared tools', () => {
  it('parses the documented CLI into the same strict tool arguments', async () => {
    expect(
      await parse(['edit', 'photo.ARW', '--patch', '-', '--preview', 'preview.jpg'], async () => '{"adjustments":{"exposure":0.2}}'),
    ).toMatchObject({ name: 'edit_image', args: { patch: { adjustments: { exposure: 0.2 } }, preview: true } });
    expect(await parse(['process', 'photo.ARW'])).toMatchObject({ name: 'process_image', args: { preview: false } });
    expect(await parse(['place', 'photo.ARW', '--highlight', '1', '--shadow', '0'])).toMatchObject({
      args: { highlight: 1, shadow: 0 },
    });
    expect(await parse(['analyze', 'photo.ARW', '--long-edge', '256'])).toMatchObject({
      name: 'analyze_image',
      args: { long_edge: 256 },
    });
    expect(
      await parse(['compare', 'photo.ARW', '--patch', '{"params":{"enlargerLensBlur":2}}', '-o', 'ab.jpg', '--long-edge', '512']),
    ).toMatchObject({
      name: 'compare_preview',
      args: { patch: { params: { enlargerLensBlur: 2 } }, long_edge: 512 },
    });
    expect(
      await parse(['compare', 'photo.ARW', '--patch', '{}', '--baseline-output', 'base.jpg']),
    ).toMatchObject({ name: 'compare_preview', args: { baseline_output: expect.stringMatching(/base\.jpg$/) } });
    expect(
      await parse(['edit', 'photo.ARW', '--patch', '{}', '--token', 'T']),
    ).toMatchObject({ name: 'edit_image', args: { previewToken: 'T' } });
    await expect(parse(['preview', 'photo.ARW'])).rejects.toThrow('needs -o');
    await expect(parse(['edit', 'photo.ARW', '--patch', '{bad}'])).rejects.toThrow('valid JSON');
    await expect(parse(['place', 'photo.ARW', '--highlight', 'NaN', '--shadow', '0'])).rejects.toThrow();
    await expect(parse(['export', 'photo.ARW', '--unknown', 'x'])).rejects.toThrow('Unknown option');
  });

  it('has a one-to-one command/tool table and rejects extra/missing/invalid arguments', () => {
    expect(tools).toHaveLength(35);
    expect(tools.filter(t => t.name.startsWith('live_')).map(t => t.command)).toEqual([
      'live-samples', 'live-plan',
      'live-state', 'live-focus', 'live-sheet', 'live-cull', 'live-mark', 'live-grade', 'live-apply', 'live-undo',
    ]);
    expect(() => checkTool('live_grade', { personalWeight: 101 })).toThrow();
    expect(() => checkTool('live_apply', {})).toThrow();
    expect(() => checkTool('live_sheet', { paths: ['  '] })).toThrow();
    expect(() => checkTool('live_plan', { action: 'import', markdown: '  ' })).toThrow();
    expect(() => checkTool('live_grade', { exposure: -25 })).not.toThrow();
    expect(() => checkTool('live_grade', { autoPortrait: {}, paths: ['a.jpg'] })).not.toThrow();
    expect(() => checkTool('live_grade', { autoPortrait: { amount: 101 } })).toThrow();
    expect(() => checkTool('live_grade', { autoPortrait: {}, paths: Array(25).fill('a') })).toThrow();
    expect(new Set(tools.map((t) => t.command)).size).toBe(tools.length);
    expect(() => checkTool('place_scene', { path: 'a', highlight: 7, shadow: 0 })).toThrow();
    expect(() => checkTool('preview_image', { path: 'a', long_edge: 64.5 })).toThrow();
    expect(() => checkTool('analyze_image', { path: 'a', long_edge: 32 })).toThrow();
    expect(() => checkTool('compare_preview', { path: 'a', patch: 'not-object' })).toThrow();
    expect(() => checkTool('edit_image', { path: 'a', patch: {}, overwrite: true })).toThrow();
    expect(() => checkTool('export_image', {})).toThrow();
    expect(() => checkTool('process_image', { path: 'a', preview: 'yes' })).toThrow();
  });

  it('reports tool failures as MCP isError, without invoking operations for bad arguments', async () => {
    const call = vi.fn().mockRejectedValue(new Refused('Access is off'));
    const image = vi.fn();
    const rpc = (method: string, params: unknown = {}) => mcp({ jsonrpc: '2.0', id: 1, method, params }, call, image, vi.fn());
    const refused = await rpc('tools/call', { name: 'get_edit', arguments: { path: 'a' } });
    expect(refused).toMatchObject({ result: { isError: true, content: [{ type: 'text', text: 'Refused: Access is off' }] } });
    expect(await rpc('tools/call', { name: 'preview_image', arguments: { path: 'a', long_edge: 999999 } })).toMatchObject({
      result: { isError: true },
    });
    expect(call).toHaveBeenCalledOnce();
    expect(await rpc('initialize')).toMatchObject({
      result: {
        protocolVersion: '2025-06-18',
        capabilities: { tools: {}, prompts: {} },
        serverInfo: { name: 'clearroll', title: 'ClearRoll', version: pkg.version },
      },
    });
    expect(await mcp({ jsonrpc: '2.0', method: 'notifications/initialized' }, call, image, vi.fn())).toBeNull();
    expect(await rpc('bad')).toMatchObject({ error: { code: -32601 } });
    expect(await rpc('prompts/get', { name: 'edit_photo', arguments: { path: 'a' } })).toHaveProperty('result.messages');
  });

  it('forbids automatic process_image in read-only MCP prompts and labels it as a write', async () => {
    expect(instructions).not.toContain('process_image' + ' once');
    expect(promptTemplate).not.toContain('Read describe_image, get_schema and ' + 'process_image');
    expect(instructions).toMatch(/process_image is a mutating write/i);
    expect(instructions).toMatch(/never run it automatically/i);
    expect(promptTemplate).toMatch(/Do not run process_image automatically/i);
    const processTool = tools.find((tool) => tool.name === 'process_image');
    expect(processTool?.description).toMatch(/Mutating write/i);
    expect(processTool?.description).toMatch(/Do not run automatically/i);
    const editTool = tools.find((tool) => tool.name === 'edit_image');
    expect(Object.keys(editTool!.inputSchema.properties)).toEqual(expect.arrayContaining(['previewToken', 'token']));
    const compareTool = tools.find((tool) => tool.name === 'compare_preview');
    expect(Object.keys(compareTool!.inputSchema.properties)).toContain('baseline_output');
    expect(tools).toHaveLength(35);
  });

  it('returns machine-readable write status on refused write tool errors', async () => {
    const refusal = Object.assign(new Refused('Invalid patch'), { outcome: { write: { state: 'not_written' } } });
    const call = vi.fn().mockRejectedValue(refusal);
    const image = vi.fn();
    const reply = await mcp({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'edit_image', arguments: { path: 'a', patch: {} } } }, call, image, vi.fn());
    const text = (reply as { result: { content: Array<{ text: string }> } }).result.content[0]!.text;
    expect(JSON.parse(text)).toMatchObject({ ok: false, refused: true, error: 'Invalid patch', write: { state: 'not_written' } });
  });
});
