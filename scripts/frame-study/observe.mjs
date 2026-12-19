// One isolated Windows desktop, one foreground open. No screenshots or raw logs.
import { spawn, execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { createHash } from 'node:crypto';
import { createServer } from 'node:net';
import { mkdirSync, readdirSync, readFileSync, realpathSync } from 'node:fs';
import { join, resolve, sep } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import assert from 'node:assert/strict';

const require = createRequire(new URL('../../desktop/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const [exe, host, profile, input, edge] = process.argv.slice(2).map((v,i) => i < 4 ? resolve(v) : Number(v));
assert(process.platform === 'win32' && input && (!edge || edge === 3840));
assert(/^frame\.(png|arw)$/i.test(input.split(sep).at(-1)), 'use an isolated anonymous copy');
mkdirSync(profile);
const env = { ...process.env, CLEARROLL_HOST_DIR: host, CLEARROLL_TEST_BRIDGE: '1' };
for (const key of Object.keys(env)) {
  if (/^(SPEKTRALAB_|CLEARROLL_)/.test(key) && !['CLEARROLL_TEST_BRIDGE','CLEARROLL_HOST_DIR'].includes(key))
    delete env[key];
}
for (const key of ['APPDATA','LOCALAPPDATA','TEMP','TMP','WEBVIEW2_USER_DATA_FOLDER','CLEARROLL_TEST_DATA_DIR']) {
  mkdirSync(env[key] = join(profile,key));
}
const server = createServer();
await new Promise((ok, fail) => server.once('error', fail).listen(0, '127.0.0.1', ok));
const port = server.address().port;
await new Promise(ok => server.close(ok));
env.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = '--remote-debugging-port=' + port +
  ' --disable-background-timer-throttling --disable-renderer-backgrounding --disable-backgrounding-occluded-windows';
const app = spawn(exe, [], { env, cwd: profile, windowsHide: true, stdio: ['ignore','ignore','pipe'] });
const events = [];
let partial = '', phase = 'connect', browser, page, summary;
app.stderr.setEncoding('utf8').on('data', s => {
  const lines = (partial + s).split(/\r?\n/);
  partial = lines.pop().slice(-200);
  for (const line of lines) {
    if (/^F65 (open|rejected|(?:take|insert|store|fallback)(?: (?:true|false|\d+))+)$/.test(line))
      events.push(line.split(' ').slice(1));
  }
});
function stop() {
  if (app.pid && app.exitCode === null && !app.signalCode) {
    try { execFileSync('taskkill', ['/T','/F','/PID',String(app.pid)], {stdio:'ignore', windowsHide:true, timeout:10000}); }
    catch { process.exitCode = 1; }
  }
}
process.on('exit', stop);
for (const signal of ['SIGINT','SIGTERM']) process.once(signal, () => process.exit(1));
const deadline = setTimeout(() => { console.error('timeout', phase); stop(); process.exit(1); }, 150000);
try {
  for (let n=0; n<100 && !browser && app.exitCode === null; ++n) {
    await sleep(300);
    browser = await chromium.connectOverCDP('http://127.0.0.1:' + port, {timeout:2000}).catch(() => null);
  }
  assert(browser);
  phase = 'bridge';
  page = browser.contexts()[0].pages()[0];
  await page.waitForFunction(() => !!globalThis.__CLEARROLL_TEST__, null, {timeout:30000});
  phase = 'ready';
  const device = await page.evaluate(async edge => {
    const t = globalThis.__CLEARROLL_TEST__;
    const {hello} = await t.waitForHostReady(30000);
    if (hello?.api !== 'vulkan') throw Error();
    if (edge) t.setSettings({previewLongEdge:edge});
    const original = Response.prototype.arrayBuffer;
    const held = new Map();
    globalThis.study = held;
    Response.prototype.arrayBuffer = async function() {
      const buf = await original.call(this);
      if (this.url.includes('spkframe')) {
        const id = Number(new URL(this.url).pathname.slice(1));
        held.set(id, buf);
        if (held.size > 4) held.delete(held.keys().next().value);
      }
      return buf;
    };
    return {api:hello.api, device:hello.device, version:hello.hostVersion};
  }, edge);
  phase = 'open';
  await page.evaluate(path => globalThis.__CLEARROLL_TEST__.openPaths([path]), input);
  phase = 'full';
  await page.waitForFunction(path => {
    const s = globalThis.__CLEARROLL_TEST__.getState();
    return s.selection === path && s.print?.tier === 'full' && !s.developing && !s.redecoding;
  }, input, {timeout:75000});
  await sleep(1800);
  phase = 'trace';
  const {frame, render, renderer, errors} = await page.evaluate(async () => {
    const t = globalThis.__CLEARROLL_TEST__;
    const {telemetry:m} = await t.getTelemetry();
    return {frame:t.getState().print, render:m.recentRenders.filter(r=>r.tier === 'full'),
      renderer:m.renderer?.backend, errors:m.errorCount};
  });
  assert.equal(errors, 0);
  assert.equal(render.length, 1);
  const r = render[0];
  assert.equal(r.status, 'presented');
  for (const k of ['width','height','format']) assert.equal(r[k],frame[k]);
  assert.equal(frame.bytes, r.width*r.height*({rgba16:8,rgba8:4}[r.format]));
  const selected = events.filter(e => e[0]==='insert' && 'view-'+e[5]===r.traceId);
  assert.equal(selected.length, 1);
  const [,id,size,shm,retain,,longEdge] = selected[0];
  assert.equal(+size, frame.bytes);
  const take = events.filter(e => e[0]==='take' && e[1]===id && e[3]==='true');
  assert.equal(take.length,1);
  phase = 'pixels';
  const digest = await page.evaluate(async id => {
    const buf = globalThis.study.get(id);
    if (!buf) throw Error();
    const hash = await crypto.subtle.digest('SHA-256', buf);
    return Array.from(new Uint8Array(hash), n=>n.toString(16).padStart(2,'0')).join('');
  }, +id);
  const stored = () => events.find(e => e[0]==='store' && e[1]===id);
  if (retain === 'true') {
    for (let i=0;i<200 && !stored() && app.exitCode === null;i++) await sleep(100);
  }
  const store = stored();
  const reads = [];
  let invalidations;
  if (retain === 'true') {
    phase = 'cache';
    assert.equal(store?.[4], 'true');
    const dir = realpathSync(await page.evaluate(async () =>
      (await globalThis.__TAURI_INTERNALS__.invoke('frame_cache_status')).path));
    assert(dir.startsWith(realpathSync(profile)+sep));
    for (const name of readdirSync(dir).filter(f=>/^[a-f0-9]{64}\.spfc$/.test(f))) {
      const data = readFileSync(join(dir,name));
      const offset = 12+data.readUInt32LE(4);
      if (createHash('sha256').update(data.subarray(offset)).digest('hex') !== digest) continue;
      const meta = JSON.parse(data.subarray(12,offset));
      assert.equal(meta.checksum, digest);
      for (const k of ['width','height','format','colorSpace']) assert.equal(meta.metadata.image[k], frame[k]);
      reads.push(...await page.evaluate(async key => {
        const times = [];
        for (let i=0;i<2;i++) {
          const start = performance.now();
          const raw = await globalThis.__TAURI_INTERNALS__.invoke('frame_cache_read',{key});
          const elapsed = performance.now()-start;
          const length = new DataView(raw).getUint32(0,true);
          if (!JSON.parse(new TextDecoder().decode(new Uint8Array(raw,8,length))).hit) throw Error();
          const sha = await crypto.subtle.digest('SHA-256',new Uint8Array(raw,8+length));
          times.push([elapsed,Array.from(new Uint8Array(sha),n=>n.toString(16).padStart(2,'0')).join('')]);
        }
        return times;
      }, name.slice(0,64)));
    }
    assert.equal(reads.length,2);
    assert(reads.every(x=>x[1]===digest));
    phase = 'invalidation';
    invalidations = await page.evaluate(async ({path,frame,id}) => {
      const call = globalThis.__TAURI_INTERNALS__.invoke;
      const configuration = {format:frame.format, display:frame.colorSpace, longEdge:frame.width, generation:1};
      const keyFor = (change, kind='print') => call('frame_cache_key',
        {descriptor:{kind,sources:[path],configuration:{...configuration,...change}}});
      const key = await keyFor({});
      if (key !== await keyFor({})) throw Error();
      const variants = [await keyFor({format:frame.format==='rgba8'?'rgba16':'rgba8'}),
        await keyFor({display:frame.colorSpace==='sRGB'?'Display P3':'sRGB'}),
        await keyFor({longEdge:frame.width+1}),await keyFor({generation:2}),await keyFor({},'original')];
      if (new Set([key,...variants]).size !== variants.length+1) throw Error();
      for (const k of variants) {
        const raw = await call('frame_cache_read',{key:k});
        const size = new DataView(raw).getUint32(0,true);
        if (JSON.parse(new TextDecoder().decode(new Uint8Array(raw,8,size))).hit !== false) throw Error();
      }
      if (await call('frame_cache_write_ref',{frameId:id,key,category:'print',metadata:{image:frame}}) !== false)
        throw Error();
      return variants.length;
    }, {path:input,frame,id:+id});
  }
  assert.equal(events.filter(e=>e[0]==='open').length,1);
  assert(!events.some(e=>e[0]==='rejected'));
  summary = {device, renderer, frame, digest, longEdge:+longEdge, shm, retain, id,
    takeMs:+take[0][2]/1e6, lease:store?.[3], storeMs:store && +store[2]/1e6, reads:reads.map(x=>x[0]),
    engine:r.engine_ms, client:r.ms, request:r.requestMs, schedule:r.schedule_ms, present:r.present_ms,
    total:r.schedule_ms+r.requestMs+r.present_ms, invalidations, events};
} catch (error) {
  console.error('FAILED', phase, error.name, error.stack?.match(/observe\.mjs:(\d+)/)?.[1], JSON.stringify(events));
  process.exitCode = 1;
} finally {
  await page?.evaluate(() => { void globalThis.__TAURI_INTERNALS__.invoke('plugin:window|close',{label:'main'}); }).catch(()=>{});
  await browser?.close().catch(()=>{});
  for (let i=0;i<80 && app.exitCode === null;i++) await sleep(100);
  if (app.exitCode !== 0) { console.error('desktop exit',app.exitCode); process.exitCode=1; stop(); }
  clearTimeout(deadline);
}
if (!process.exitCode && summary && !events.some(e=>e[0]==='rejected'))
  console.log(JSON.stringify(summary));
else process.exitCode = 1;
