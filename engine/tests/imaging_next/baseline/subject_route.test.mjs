import assert from 'node:assert/strict';
import test from 'node:test';
import { observe } from './subject_route.mjs';

async function capture(change, display, track=false) {
  const geometry = { crop: { x: .1, y: .15, width: .6, height: .6 }, flipH: false };
  const local = [{ kind: 'subject', exposure: -1 }];
  const state = { hello: { api: 'vulkan' }, engineSession: 'live', hdrPreviewActive: false };
  const bridge = {
    getState: () => state,
    getFullSidecar: () => ({ geometry, adjustments: { enabled: true, local } }),
  };
  const backend = { api: 'vulkan', render_core: 'native-vulkan' };
  const grade = () => ({ adjustments: { localAdjustments: structuredClone(local) } });
  const q = { ...grade(), session: 'live', process_version: 2, geometry: structuredClone(geometry),
    format: display ? 'rgba16' : 'tiff16', long_edge: 0, color_space: 'sRGB', generation: 4, trace_id: 'frame', tier: 'full', path: 'target' };
  const timing = { local_grade: 1, local_mask: 2, optical_dodge_burn: 0 };
  const r = { ...q, print_cached: true, timings_ms: timing, bytes: 10,
    optical_dodge_burn: { active: false, uploaded: false, bytes: 0, ms: 0 } };
  const telemetry = { linearDrawCount: 0 };
  const event = { traceId: 'frame', reprinted: true, engine_stages_ms: { ...timing, film: 0, print: 0 } };
  const reply = { result: r, payload: new Uint8Array(display ? 8 : 0) };
  const transport = { kind: 'tauri', request: async () => reply };
  const monitor = observe(transport, backend, bridge, () => telemetry, grade, () => true,track);
  const mark = monitor.mark();
  change({ q, r, state, backend, event, telemetry, transport });
  const original = structuredClone(q);
  assert.equal(await transport.request(display ? 'render_view' : 'export_frame', q), reply);
  assert.deepEqual(q, original);
  const check = (since, payload, path) => display
    ? monitor.display(payload, since, event) : monitor.tiff(since, path);
  const valid = e => e.vulkan && e.wire && e.bound;
  assert.ok(!valid(check(monitor.mark(), reply.payload, 'target')));
  assert.ok(!valid(check(mark, reply.payload.slice(), 'stale')));
  const result = valid(check(mark, reply.payload, 'target'));
  await transport.request('prepare_linear_view', {});
  const after = check(mark, reply.payload, 'target');
  assert.equal(after.prepared, 1);
  assert.equal(valid(after), result);
  return result;
}

test('overlap requires explicit ISNet CPU outcome on the integrated host', async () => {
  for(const display of [false,true]){
    const outcome={source:'ai', model:'isnet', provider:'CPU', requested_ep:'cpu',
      inferred:false,cache:'mask',cpu_fallback:false};
    const run=patch=>capture(({r})=>{r.subject_ai={...outcome,...patch}},display,true);
    assert.ok(await run({}));
    assert.ok(!await capture(()=>{},display,true));
    for (const patch of [{cache:'none'}, {cpu_fallback:true}, {source:'colour'},
      {model:'other'}, {provider:'DML'}, {inferred:true}])
      assert.ok(!await run(patch));
  }
});

for (const display of [true, false]) {
  test(display ? 'presented buffer' : 'written TIFF', async () => {
    assert.ok(await capture(() => {}, display));
    for (const mutation of [
      ({ q }) => q.process_version = 1,
      ({ q }) => q.session = 'stale',
      ({ q }) => q.adjustments.localAdjustments = [],
      ({ q }) => q.adjustments.localAdjustments[0].exposure = 0,
      ({ q }) => q.adjustments.opticalDodgeBurn = [{}],
      ({ q }) => q.geometry.crop.x = .3,
      ({ r }) => r.optical_dodge_burn.active = true,
      ({ r }) => r.optical_dodge_burn.ms = 1,
      ({ r }) => r.timings_ms.optical_dodge_burn = 1,
      ({ state }) => state.hdrPreviewActive = true,
      ({ telemetry }) => telemetry.linearDrawCount++,
      ({ backend }) => backend.render_core = 'other',
      ({ transport }) => transport.kind = 'mock',
      ...(display ? [
        ({ r }) => r.generation--,
        ({ event }) => event.traceId = 'stale',
        ({ event }) => event.engine_stages_ms.print = 1,
        ({ event }) => event.engine_stages_ms.local_grade = 0,
      ] : [
        ({ r }) => r.print_cached = false,
        ({ q }) => q.color_space = 'Display P3',
        ({ r }) => r.color_space = 'Display P3',
        ({ r }) => r.path = 'stale',
        ({ r }) => r.bytes = 0,
        ({ q }) => q.long_edge = 100,
      ]),
    ]) assert.ok(!await capture(mutation, display), String(mutation));
  });
}
