import assert from 'node:assert/strict';

export function checkPageChain(pages, expected) {
  assert.equal(pages.length, Math.max(1, Math.ceil(expected.length / 500)), 'page count');
  pages.forEach((p, i) => {
    const offset = i*500;
    assert.equal(p.adapter, 'sqlite');
    assert.equal(p.index, i+1);
    assert.equal(p.after ?? null, expected[offset-1] ?? null);
    assert.equal(p.count, Math.min(expected.length-offset, 500));
    assert.equal(p.nextCursor, offset+500 < expected.length ? expected[offset+499] : null);
  });
}

export function verifyTrace(trace, arm, data, rapid, diagnostic) {
  const { input, events, elapsed, state, calls } = trace;
  assert.deepEqual(input.map(i => i.flag), rapid ? ['pick','reject','pick'] : ['pick']);
  assert(Object.values(elapsed).every(t => Number.isFinite(t) && t>0));
  assert(elapsed.listStableMs >= elapsed.firstScreenMs);
  const refresh = events.filter(e => e.type === 'refresh' && e.eligible);
  assert.equal(refresh.length, input.length, 'each input must be eligible');
  assert.equal(new Set(refresh.map(e => e.gen)).size, input.length);
  assert(refresh.every(e => e.arm === arm && e.shortcut === (arm === 'B')));
  const last = refresh.at(-1);
  const final = events.filter(e => e.gen === last.gen);
  const pages = events.filter(e => e.type === 'page');
  assert.equal(trace.ipcCount, pages.length, 'observed IPC count');
  const applied = events.filter(e => e.type === 'applied');
  const dropped = events.filter(e => e.type === 'dropped');
  const recompute = events.filter(e => e.type === 'recompute');
  assert(!dropped.some(e => ['query-error','cursor-loop'].includes(e.reason)));
  for (const e of applied) {
    assert.equal(refresh.findLast(r => r.seq < e.seq)?.gen,e.gen,'late apply');
  }
  for (const e of refresh.slice(0,-1)) {
    if (applied.some(a=>a.gen===e.gen)) continue;
    assert(dropped.some(d=>d.reason==='stale-response' && d.gen===e.gen),'missing stale guard');
  }
  assert.equal(final.filter(e => e.type === 'applied').length, 1);
  assert.equal(state.filters.flag, 'pick');
  assert(state.catalogIsPersisted && state.supportsNative);
  if (arm === 'A') {
    checkPageChain(final.filter(e => e.type === 'page'), data.pick);
    assert.equal(state.browseResult.size, data.pick.length);
    assert(state.browseResult.catalogBound && state.browseResult.filtersBound);
    assert(recompute.some(e => e.mode === 'native' && e.t >= last.t));
    assert(applied.every(e => e.mode === 'native'));
  } else {
    assert.equal(state.browseResult, null);
    assert.equal(pages.length, 0);
    assert(applied.every(e => e.mode === 'memory'));
    assert(!recompute.some(e => e.mode === 'native'));
  }
  assert(recompute.some(e => e.mode === 'memory'));
  if (diagnostic) {
    assert.equal(calls.length, pages.length);
    for (const call of calls) {
      const paths = data[call.query.flag];
      const offset = call.query.after ? paths.indexOf(call.query.after)+1 : 0;
      if (call.query.after) assert(offset);
      assert.equal(call.query.limit, 500);
      assert.deepEqual(call.paths, paths.slice(offset,offset+500));
      assert.equal(call.cursor, offset+500 < paths.length ? paths[offset+499] : null);
    }
  }
  const stale = pages.filter(p => dropped.some(d => d.gen === p.gen && d.reason === 'stale-response' &&
    !applied.some(e => e.gen === p.gen)));
  return {
    ...elapsed, firstCells:trace.first.seen, finalCells:trace.stable.seen,
    inputs:input.length, burstMs:input.at(-1).t-input[0].t, queryCalls:pages.length,
    finalPages:final.filter(e => e.type === 'page').length,
    skipped:refresh.filter(e => e.shortcut).length, published:!!state.browseResult,
    discardedPages:stale.length, discardedPageMs:stale.reduce((s,p)=>s+p.ms,0),
    commits:events.filter(e => e.type === 'react-commit').length,
    recomputes:recompute.length, nativeRecomputes:recompute.filter(e => e.mode === 'native').length,
    maxFrameMs:trace.frameGaps.length ? Math.max(...trace.frameGaps) : null,
    longTasks:trace.long?.length ?? null,
    longMs:trace.long?.reduce((s,t)=>s+t[1],0) ?? null,
    viewport:trace.viewport,
  };
}

export function resources(before, after) {
  const totals = {};
  for (const [id,a] of Object.entries(after)) {
    const b = before[id];
    if (!b || b.role !== a.role) continue;
    const row = totals[a.role] ??= { cpuMs:0, readBytes:0, rssBefore:0, rssAfter:0, privateDelta:0 };
    row.cpuMs += a.cpuMs-b.cpuMs;
    row.readBytes += a.readBytes-b.readBytes;
    row.rssBefore += b.rss;
    row.rssAfter += a.rss;
    row.privateDelta += a.private-b.private;
  }
  return { totals, changed:Object.keys({...before,...after}).filter(id=>!before[id] || !after[id]).length };
}
