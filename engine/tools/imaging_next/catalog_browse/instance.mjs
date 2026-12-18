import { createRequire } from 'node:module';
import { spawn } from 'node:child_process';
import { createServer } from 'node:net';
import { createInterface } from 'node:readline';
import { once } from 'node:events';
import { setTimeout as delay } from 'node:timers/promises';
import { join, resolve } from 'node:path';
import { openSync, closeSync, mkdirSync, writeFileSync } from 'node:fs';
import assert from 'node:assert/strict';

const desktop = resolve(import.meta.dirname, '../../../../desktop');
const { chromium } = createRequire(join(desktop, 'package.json'))('playwright');

export function fresh(path) {
  mkdirSync(path);
  writeFileSync(join(path, '.synthetic'), '65F', { flag: 'wx' });
  return path;
}

async function portForLaunch() {
  const server = createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const { port } = server.address();
  server.close();
  await once(server, 'close');
  return port;
}

export async function trial({ exe, host, profile, study }, operation) {
  const port = await portForLaunch();
  const fd = openSync(join(profile, 'guard.log'), 'a');
  const guard = spawn('python', ['-B', '-u', join(import.meta.dirname, 'guard.py'),
    exe, profile, String(port), host], { windowsHide: true, stdio: ['pipe', 'pipe', fd] });
  closeSync(fd);
  const channel = createInterface({ input: guard.stdout })[Symbol.asyncIterator]();
  const finished = once(guard, 'exit');
  async function rpc(command) {
    if (command) guard.stdin.write(command + '\n');
    const line = await channel.next();
    assert(!line.done, 'guard exited, inspect isolated guard.log');
    return JSON.parse(line.value);
  }
  let browser;
  try {
    assert((await rpc()).owned);
    const deadline = Date.now() + 60000;
    browser = await chromium.connectOverCDP('http://127.0.0.1:' + port, { timeout: 30000 });
    let page;
    while (Date.now() < deadline) {
      page = browser.contexts().flatMap(c => c.pages()).find(p => /^https?:\/\/tauri\.localhost\//.test(p.url()));
      if (page) break;
      await delay(80);
    }
    assert(page, 'no Tauri page');
    const errors = [];
    page.on('pageerror', err => errors.push(err.message));
    const diagnostics = [];
    page.on('console', msg => { if (msg.type()==='error') diagnostics.push(msg.text().slice(0,300)); });
    try {
      await page.waitForFunction(() => !!window.__CLEARROLL_TEST__, undefined, { timeout: 10000 });
    } catch (error) {
      const info = await page.evaluate(() => [location.origin, document.body.innerText.slice(0,200),
        !!window.__crBrowse, [...document.scripts].map(s=>s.src)]);
      writeFileSync(join(profile,'bridge-error.json'), JSON.stringify({info,errors,diagnostics}));
      throw error;
    }
    const config = await page.evaluate(async () => ({
      ...await window.__TAURI_INTERNALS__.invoke('test_bridge_config'),
      probe: !!window.__crBrowse, url: location.origin,
    }));
    assert(config.enabled && resolve(config.dataDir) === join(profile, 'app'));
    assert.equal(config.probe, study);
    const result = await operation(page, () => rpc('sample'));
    assert.deepEqual(errors, []);
    await page.evaluate(() => {
      void window.__TAURI_INTERNALS__.invoke('plugin:window|close', { label: 'main' });
    }).catch(() => {});
    assert.equal((await rpc('exit')).code, 0, 'abnormal desktop exit');
    return result;
  } finally {
    guard.stdin.end();
    await browser?.close().catch(() => {});
    const timer = setTimeout(() => guard.kill(), 25000);
    try { await finished; } finally { clearTimeout(timer); }
  }
}
