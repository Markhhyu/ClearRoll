// Vite pre-transform for the private test server only. Reject even non-anchor drift.
import { createHash } from 'node:crypto';

export const patches = {
  'state/adjustments.ts': ['a57c7f714feafa37d0d6377b98ad8a40f143f9f1', [
    ['const next = fn(s.sidecar.adjustments);', 'mutate'],
    ['if (jsonEqual(next, s.sidecar.adjustments)) return;', 'equal'],
    ['if (!opts.coalesce) deps.pushUndo();', 'undo'],
    ['set({ sidecar: { ...s.sidecar, adjustments: next } } as Partial<S>);', 'store'],
    ['deps.scheduleSave();', 'save'],
  ]],
  'state/history.ts': ['4645370923fb6d94102f4fb4ec619c7124a9bce6', [
    ['const entry = deps.snapshot();', 'snapshot'],
  ]],
  'state/renderScheduler.ts': ['45d8688b69d620fcacda03295f37b70ee44a4e36', [
    ['this.fullTimer = setTimeout(() => {', 'arm', 'gen', true],
    ['run(gen);', 'fire', 'gen', true],
  ]],
  'state/sessionRuntime.ts': ['20967671268542e57bfedbdb2d1815eb57fff8d4', [
    ["const descriptor = cachedDisplayDescriptor('print', s, tier);", 'descriptor', 'gen,tier'],
    ['const [cacheKey, , cameraKey] = tier', 'keysSent', 'gen,tier', true],
    ['const traceId = nextRenderTraceId();', 'keysReady', 'gen,tier,traceId'],
    ['const received = performance.now();', 'received', 'gen,tier,traceId'],
    ['else await refreshExposureReading(gen);', 'exposure', 'gen'],
    ["set({ imageVersion: get().imageVersion + 1, badge: 'full', subjectOutcome: r.subjectOutcome });", 'thumbStart', 'gen'],
    ['await refreshThumb();\n      scheduleLatitudeRefresh();\n    } catch (e) {', null,
     "await refreshThumb(); window.__at?.('thumbDone',gen);\n      scheduleLatitudeRefresh();\n    } catch (e) {"],
  ]],
  'state/sidecarPersistence.ts': ['1aa88145df34b38433f39c010aaebea6c682d754', [
    ['const document = encodeSidecar(s.sidecar);','encodeStart','revision',true],
    ['const document = encodeSidecar(s.sidecar);','encoded','revision'],
    ['await platform().sidecarSave(path, document);','saved','revision'],
  ]],
  'host/client.ts': ['88bc8ea2db83de2a13af9c319c77b206c0025ee7', [
    ['const snapshot = structuredClone(opts);\n    const state = this.cachedReadyState', 'cloneStart', 'opts.generation,tier,opts.trace_id', true],
    ["if (snapshot.no_film && !(state.phase === 'ready'", 'cloned','snapshot.generation,tier,snapshot.trace_id', true],
    ['const r = await this.call<RenderViewResult>(', 'grade','snapshot.generation,tier,snapshot.trace_id', true],
    ["if (r.result.generation !== snapshot.generation)", 'reply', 'r.result.generation,tier,r.result.trace_id,r.result._rpc,r.result._cmd',true],
  ]],
  'host/tauriTransport.ts': ['19b17ae6eb0b133e90941d2c93ac39f96672e239', [
    ["const buf = await invoke<ArrayBuffer>('host_request', { method, params, timeoutMs: opts.timeoutMs });",
     null, `const stamp = (part) => { if (method==='render_view') window.__at?.(part,params.generation,params.tier,params.trace_id) };
     stamp('invoke');
     const sent=invoke<ArrayBuffer>('host_request', { method, params, timeoutMs: opts.timeoutMs });
     stamp('sent');
     const buf=await sent;
     stamp('header');`],
  ]],
  'host/frameReply.ts': ['3b34704cb77628f0673b2d652ea79ef9a4f3205f', [
    ['if (typeof h._frame_id === \'number\') {', null,
     `const note=(part)=>{ if(method==='render_view') window.__at?.(part,h.result.generation,h.result.tier,h.result.trace_id) };
     note('decoded');
     if (typeof h._frame_id === 'number') {`],
    ['const res = await fetch(resolveFrameUrl(String(h._frame_id)));', null,
     "const res = await fetch(resolveFrameUrl(String(h._frame_id))); note('fetch');"],
    ['tagFrameTransportId(bytes, h._frame_id);', null,
     "tagFrameTransportId(bytes, h._frame_id); note('bytes');"],
  ]],
};

// The light repeat observes the unchanged native pair. Track the fast-return
// path when the previous full render still owns inFlight. Observe existing
// promises, never await a new one or change their launch order.
const detail = [
  ['if (renderScheduler.inFlight) return;',null,
    "window.__at?.(renderScheduler.inFlight?'queued':'admit',renderScheduler.current); if (renderScheduler.inFlight) return;"],
  ['const keysReady = Promise.all([keyTask,',null,
    "let atCamera; const keysReady = Promise.all([keyTask,"],
  ["? displayCacheKey(cameraDescriptor(s.selection)) : null]);",null,
    `? (atCamera=displayCacheKey(cameraDescriptor(s.selection))) : null]);
     if(tier==='full' && window.__at) {
       const observe = window.__at;
       keyTask.then(k=>observe(k?'printKey':'invalidKey',gen));
       atCamera?.then(k=>observe(k?'cameraKey':'invalidKey',gen));
     }`],
];

export function transform(code, id, lean=false) {
  for (const [name,[pin,edits]] of Object.entries(patches)) {
    if (!id.endsWith('/src/'+name)) continue;
    code=code.replaceAll('\r\n','\n');
    const hash=createHash('sha1').update('blob '+Buffer.byteLength(code)+'\0').update(code).digest('hex');
    if(hash!==pin) throw new Error('attribution drift '+name);
    const rules=lean && name==='state/sessionRuntime.ts' ? [...edits,...detail] : edits;
    for(const [anchor,label,args='0',before] of rules) {
      if(code.split(anchor).length!==2) throw new Error('anchor '+name+' '+anchor);
      const mark="window.__at?.('"+label+"',"+args+");\n";
      code=code.replace(anchor, label===null ? args : before ? mark+anchor : anchor+'\n'+mark);
    }
    return code;
  }
}
