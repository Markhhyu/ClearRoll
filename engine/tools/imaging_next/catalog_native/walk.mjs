// One Node process + one native process per pair, newline framed UTF-8.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { createRequire } from 'node:module';
import { createInterface } from 'node:readline';
import { compactPage } from './decode.mjs';

const desktop = new URL('../../../../desktop/package.json', import.meta.url);
const require = createRequire(desktop);
const ts = require('tsx/cjs/api');
const runtime = { node: process.version, tsx: require('tsx/package.json').version };
const { decodeCatalog } = ts.require('./src/shared/catalog.ts', desktop.href);
const limit = 500;
const sha = (data) => createHash('sha256').update(JSON.stringify(data)).digest('hex');

function expectedPaths(name, rows, picks) {
  const pad = (n, w) => String(n).padStart(w, '0');
  const keys = Array.from({ length: rows }, (_, i) => {
    const roll = pad(Math.floor(i / 1000) + 1, 4);
    const frame = pad(i % 1000 + 1, 6);
    return i % 23 === 0 ? 'D:\\合成\\' + name + '\\卷-' + roll + '\\帧-' + frame + '.ARW'
      : 'D:\\Synthetic\\' + name + '\\Roll-' + roll + '\\Frame-' + frame + '.ARW';
  }).sort();
  const offset = Math.floor(rows / (2 * picks));
  return name === 'cluster' ? keys.slice((rows - picks) / 2, (rows + picks) / 2)
    : Array.from({ length: picks }, (_, i) => keys[Math.floor(i * rows / picks) + offset]);
}

function verify(pages, expected, start) {
  const trace = [];
  for (const { after, paths, nextCursor } of pages) {
    const end = start + limit;
    assert.equal(after, expected[start - 1] ?? null);
    assert.deepEqual(paths, expected.slice(start, end));
    assert.equal(nextCursor, end < expected.length ? expected[end - 1] : null);
    trace.push([after, paths, nextCursor]);
    start = end;
  }
  return sha(trace);
}

async function run(binary, name, order, timeout, mode) {
  assert.ok(['path', 'scan', 'visit'].includes(mode));
  const child = spawn(binary, [mode + '-' + name, order], {
    stdio: ['pipe', 'pipe', 'inherit'], timeout, windowsHide: true,
  });
  const closed = once(child, 'close');
  const lines = createInterface({ input: child.stdout, crlfDelay: Infinity })[Symbol.asyncIterator]();
  const receive = async () => {
    const { value, done } = await lines.next();
    if (done) throw new Error('truncated response');
    return value;
  };
  const results = [];
  try {
    let expected;
    for (const arm of order) {
      const meta = JSON.parse(await receive());
      meta.runtime = runtime;
      assert.equal(meta.arm, arm);
      assert.equal(meta.case, name);
      expected ??= expectedPaths(name, meta.rows, meta.picks);
      const deep = Math.floor(expected.length * 0.75 / limit);
      const wire = mode === 'path' ? null : createHash('sha256');
      let verificationMs = 0;
      const request = async (after, paths, warm = false) => {
        // Exactly one reply per request. Rust waits for another request or an
        // acknowledgement before writing again. Count bytes without re-encoding.
        const before = child.stdout.bytesRead;
        const start = performance.now();
        const query = { flag: 'pick', limit };
        if (after !== null) query.after = after;
        child.stdin.write(JSON.stringify(query) + '\n');
        const line = await receive();
        const received = mode === 'visit' ? performance.now() : 0;
        const page = JSON.parse(line);
        const { entries, nextCursor } = arm === 'A' || mode !== 'path'
          ? { entries: decodeCatalog({ entries: page.entries }).entries, nextCursor: page.nextCursor }
          : compactPage(page);
        // Keep only the path sequence for later validation. Retaining all
        // decoded entries or wire strings would inflate A's live heap.
        const sequence = [];
        for (const e of entries) {
          paths.add(e.path);
          sequence.push(e.path);
        }
        const end = performance.now();
        const ms = end - start;
        const bytes = child.stdout.bytesRead - before - 1; // exclude LF
        if (warm) assert.equal(bytes, Buffer.byteLength(line));
        // Pause the walk clock around verification. Do not retain the full
        // response strings across pages, which would alter memory pressure.
        if (!warm && wire) {
          const pause = performance.now();
          wire.update(line).update('\n');
          verificationMs += performance.now() - pause;
        }
        return { after, paths: sequence, nextCursor, bytes, ms,
          clientNs: received ? Math.round((end - received) * 1e6) : null };
      };
      for (const offset of [0, deep * limit]) {
        const page = await request(expected[offset - 1] ?? null, new Set(), true);
        verify([page], expected, offset);
      }
      const start = performance.now();
      const paths = new Set(), cursors = new Set(), pages = [];
      let after = null;
      do {
        const page = await request(after, paths);
        pages.push(page);
        after = page.nextCursor;
        if (after !== null) {
          if (typeof after !== 'string' || cursors.has(after)) throw new Error('bad cursor');
          cursors.add(after);
        }
        if (pages.length > Math.ceil(expected.length / limit)) throw new Error('too many pages');
      } while (after !== null);
      const walk = performance.now() - start - verificationMs;
      const trace = verify(pages, expected, 0);
      assert.deepEqual([...paths], expected);
      const sizes = pages.map(p => p.bytes);
      results.push({ meta, trace, count: paths.size, pages: pages.length,
        ms: [pages[0].ms, pages[deep].ms, walk],
        bytes: [sizes[0], sizes[deep], sizes.reduce((a, b) => a + b, 0)] });
      child.stdin.write('done\n');
      if (wire) {
        const result = results.at(-1);
        result.wire = wire.digest('hex');
        result.mode = mode;
        if (mode === 'visit') {
          const stats = JSON.parse(await receive());
          assert.equal(stats.arm, arm);
          assert.equal(stats.counters.length, pages.length);
          result.counters = stats.counters.map((s, i) => ({ ...s, clientNs: pages[i].clientNs }));
        }
      }
    }
    child.stdin.end();
    assert.deepEqual(JSON.parse(await receive()), { done: order, image: results[0].meta.image });
    assert.equal((await lines.next()).done, true);
    assert.deepEqual(await closed, [0, null]);
    return results;
  } finally {
    if (child.exitCode === null && child.signalCode === null) child.kill();
    await closed;
  }
}

const [binary, name, order, timeout = '1800000', mode = 'path'] = process.argv.slice(2);
assert.ok(Number(timeout) > 0 && Number(timeout) <= 1800000);
console.log(JSON.stringify(await run(binary, name, order, Number(timeout), mode)));
