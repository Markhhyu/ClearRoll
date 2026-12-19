import assert from 'node:assert/strict';
import { join, basename, dirname, resolve } from 'node:path';
import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { trial, fresh } from './instance.mjs';
import { cloneProfile, fixture, plan, seed, sha } from './fixture.mjs';
import { observe } from './measure.mjs';
import { verifyTrace, resources } from './verify.mjs';

const flag = '[data-testid=library-flag-filter]';
const save = (file, data) => writeFileSync(file, JSON.stringify(data), { flag:'wx' });
const hashPaths = paths => sha(JSON.stringify(paths.map(p => basename(p))));
const gridReady = async page => {
  await page.waitForFunction(() => {
    const cells = [...document.querySelectorAll('.library-cell')];
    const probe = window.__crBrowse;
    return document.visibilityState === 'visible' && cells.length &&
      cells.every(cell => cell.querySelector('img')?.naturalWidth) &&
      (!probe || (!probe.inFlight.query && !probe.inFlight.refresh));
  }, undefined, { timeout:60000 });
  await page.evaluate(() => new Promise(ok => requestAnimationFrame(() => requestAnimationFrame(() => ok()))));
};
async function assertPaths(page, expected) {
  const paths = await page.evaluate(() => window.__crBrowse?.visible ??
    window.__CLEARROLL_TEST__.libraryGetEntries().visible.map(e => e.path));
  assert.equal(paths.length, expected.length);
  const bad = paths.findIndex((p,i) => expected[i] !== p);
  assert.equal(bad,-1,'first wrong path index ' + bad);
  return hashPaths(paths);
}

async function selection(page, data, profile, exportImages) {
  const cells = page.locator('.library-cell');
  const selected = () => page.evaluate(() => window.__crBrowse.state.selection);
  await cells.nth(0).locator('.library-cell-name').click();
  assert.deepEqual(await selected(), data.pick.slice(0,1));
  await page.keyboard.press('ArrowRight');
  assert.deepEqual(await selected(), data.pick.slice(1,2));
  await cells.nth(3).locator('.library-cell-name').click({ modifiers:['Shift'] });
  const paths = await selected();
  assert.deepEqual(paths, data.pick.slice(1,4));
  if (exportImages) {
    const dir = join(profile,'export');
    mkdirSync(dir);
    const results = await page.evaluate(async dir => {
      const bridge = window.__CLEARROLL_TEST__;
      const paths = bridge.libraryGetEntries().selection;
      return bridge.exportBatch({ paths, dir, format:'jpeg', workers:1, longEdge:512 });
    }, dir);
    save(join(profile,'export.json'),results);
    assert.deepEqual(results.items.map(i => i.path), paths);
    assert.equal(new Set(results.items.map(i => i.outcome?.path)).size, paths.length);
    for (const {outcome} of results.items) {
      assert.equal(outcome.kind,'written');
      assert.equal(dirname(outcome.path),dir);
      assert(outcome.width>0 && outcome.height>0 && statSync(outcome.path).size>0);
      assert.equal(readFileSync(outcome.path).readUInt16BE(0),0xffd8);
    }
  }
  return { selectionExportSha256:hashPaths(paths), exported:exportImages ? paths.length : 0 };
}

async function runArm(options, data, arm, diagnostic) {
  const {profile, study} = options;
  return trial(options, async (page,sample) => {
    await gridReady(page);
    await assertPaths(page, data.all);
    await page.waitForFunction(() => !!window.__CLEARROLL_TEST__.getState().hello, undefined, {timeout:60000});
    const api = await page.evaluate(() => window.__CLEARROLL_TEST__.getState().hello.api);
    assert.equal(api,'vulkan');
    assert.equal(await page.locator('[role=dialog]').count(),0,'obstructed window');
    const nativeRevision = await page.evaluate(() => window.__TAURI_INTERNALS__.invoke('catalog_agent_revision'));
    if (!study) {
      await page.locator(flag).selectOption('pick');
      await gridReady(page);
      await assertPaths(page,data.pick);
      return {normal:true, nativeRevision};
    }
    const {proof,state} = await page.evaluate(() => ({ proof:window.__crBrowse.loadProof, state:window.__crBrowse.state }));
    save(join(profile,'proof.json'),{proof,state,nativeRevision});
    assert.equal(proof.source,'sqlite');
    assert(proof.complete && proof.bound && state.catalogIsPersisted && state.supportsNative);
    assert.equal(proof.pages, Math.ceil(data.all.length/1000));
    assert.equal(proof.rawRows, data.all.length);
    assert.equal(proof.decodedEntries, data.all.length);
    assert.equal(proof.droppedRows,0);
    assert(proof.nextRowTerminated && proof.revisionStable);
    assert.equal(proof.updatedAt,state.updatedAt);
    assert.equal(proof.updatedAt,1);
    assert.equal(proof.pageLog.length,proof.pages);
    for (const [i,p] of proof.pageLog.entries()) {
      assert.equal(p.afterRow,i*1000);
      assert.equal(p.count,1000);
      assert.equal(p.nextRow,i+1===proof.pages ? null : (i+1)*1000);
      assert.equal(p.agentRevision,nativeRevision);
    }
    assert.equal(state.agentRevision ?? 0,nativeRevision);
    assert.equal(proof.agentRevision,nativeRevision);
    assert.equal(state.filters.flag,'all');
    assert.equal(state.sort.key,'date');
    assert.equal(state.sort.descending,true);
    const summary = {arm, full:data.all.length, revision:nativeRevision, loadPages:proof.pages,
      complete:proof.complete && proof.bound, persisted:state.catalogIsPersisted, native:state.supportsNative};
    for (const phase of ['first','warm','rapid']) {
      if (phase !== 'first') {
        await page.locator(flag).selectOption('all');
        await gridReady(page);
        await assertPaths(page,data.all);
      }
      const rapid = phase === 'rapid';
      const before = diagnostic ? await sample() : null;
      await page.evaluate(observe,{ expected:data.pick.slice(0,256), arm, rapid, diagnostic });
      for (const value of rapid ? ['pick','reject','pick'] : ['pick']) {
        await page.locator(flag).selectOption(value);
      }
      const trace = await page.evaluate(() => window.__measure());
      const after = diagnostic ? await sample() : null;
      save(join(profile,phase+'.json'),trace);
      summary[phase] = verifyTrace(trace,arm,data,rapid,diagnostic);
      if (diagnostic) summary[phase].resources = resources(before, after);
      summary[phase].visibleSha256 = await assertPaths(page,data.pick);
    }
    Object.assign(summary, await selection(page,data,profile,diagnostic));
    if (diagnostic) {
      await page.evaluate(() => {
        const p = window.__crBrowse;
        p.clear();
        p.arm = 'A';
        window.__CLEARROLL_TEST__.librarySetFilters({flag:'reject'});
      });
      await page.waitForFunction(() => window.__crBrowse.events.some(e=>e.type==='refresh' && e.eligible));
      await page.evaluate(() => {
        window.__crBrowse.arm = 'B';
        window.__CLEARROLL_TEST__.librarySetFilters({flag:'pick'});
      });
      await page.waitForFunction(() => window.__crBrowse.events.some(e=>e.type==='applied' && e.mode==='memory')
        && !window.__crBrowse.inFlight.refresh);
      const switchEvents = await page.evaluate(() => window.__crBrowse.events);
      const skip = switchEvents.find(e=>e.type==='refresh' && e.shortcut);
      assert(skip);
      assert(!switchEvents.some(e=>e.seq>skip.seq && e.type==='applied' && e.mode==='native'));
      summary.staleResponses = switchEvents.filter(e=>e.reason==='stale-response').length;
      if (data.group==='primary') assert(summary.staleResponses>0);
      await assertPaths(page,data.pick);
      await page.evaluate(() => {
        window.__crBrowse.arm = 'A';
        window.__CLEARROLL_TEST__.librarySetFilters({flag:'pick'});
      });
      await page.waitForFunction(seq => window.__crBrowse.events.some(e=>e.seq>seq &&
        e.type==='applied' && e.mode==='native'),skip.seq);
      const back = await page.evaluate(() => window.__crBrowse.events);
      save(join(profile,'switch.json'),back);
      assert.equal(back.filter(e=>e.seq>skip.seq && e.type==='page' && e.gen>skip.gen).length,
        Math.ceil(data.pick.length/500));
      await assertPaths(page,data.pick);
    }
    if (diagnostic && data.group === 'small') {
      await page.evaluate(async ({arm,path}) => {
        const p = window.__crBrowse;
        p.clear();
        p.arm = arm;
        await window.__CLEARROLL_TEST__.librarySetFlag('reject',[path]);
      },{arm,path:data.pick.at(-1)});
      await page.waitForFunction(() => window.__crBrowse.events.some(e=>e.type==='applied') &&
        !window.__crBrowse.inFlight.refresh);
      const saved = await page.evaluate(() => ({
        state:window.__crBrowse.state, events:window.__crBrowse.events,
      }));
      save(join(profile,'post-save.json'),saved);
      assert(saved.state.catalogIsPersisted);
      assert.equal(saved.events.filter(e=>e.type==='page').length,3,'must not inherit proof after save');
      await assertPaths(page,data.pick.slice(0,-1));
      // Noncanonical text passed to the real writer. Only after all timed
      // work and exports on this disposable copy. Explicitly reopen below.
      await page.evaluate(row => window.__TAURI_INTERNALS__.invoke('catalog_db_upsert_entries',
        {entries:[row],updatedAt:2}), {...data.rows[2],filmStock:'  測試_50D  '});
    }
    return summary;
  });
}

async function boundary(options, data, arm) {
  return trial(options, async page => {
    await gridReady(page);
    const changed = await page.evaluate(path => window.__CLEARROLL_TEST__.libraryGetEntries()
      .visible.find(entry=>entry.path===path)?.flag,data.pick.at(-1));
    assert.equal(changed,'reject');
    const status = await page.evaluate(arm => {
      const p = window.__crBrowse;
      p.arm = arm;
      p.clear();
      window.__CLEARROLL_TEST__.librarySetFilters({flag:'pick',ratingMin:2,filmStock:'測試_50D'});
      return p.loadProof.complete && p.state.catalogIsPersisted;
    },arm);
    assert(status);
    await page.waitForFunction(() => window.__crBrowse.events.some(e=>e.type==='applied') &&
        window.__crBrowse.inFlight.refresh===0);
    const result = await page.evaluate(() => ({
      events:window.__crBrowse.events, visible:window.__crBrowse.visible,
      state:window.__crBrowse.state,
    }));
    save(join(options.profile,'boundary.json'),result);
    assert.equal(result.events.filter(e=>e.type==='page').length,arm==='A'?1:0);
    const local = result.events.find(e=>e.type==='recompute' && e.mode==='memory');
    assert(local);
    assert.deepEqual(result.visible,arm==='A'?[]:[data.pick[0]]);
    return result.visible.length;
  });
}

const [mode, root, exe, host, only] = process.argv.slice(2);
assert.equal(process.platform,'win32');
assert(['normal','smoke','aa','diagnostic','timing'].includes(mode));
assert(!only || Object.hasOwn(plan,only));
assert(!existsSync(root) && resolve(root)===root, 'fresh absolute output directory required');
assert(existsSync(join(host,'clearroll-host.exe')) && existsSync(join(host,'engine','io','sRGB.icc')));
assert(existsSync(exe) && resolve(exe)===exe);
fresh(root);
const study = mode !== 'normal';
const diagnostic = mode === 'diagnostic' || mode === 'smoke';
const base = {exe, host, study};
const version = sha(readFileSync(exe));
const begin = Date.now();
for (const [group, [,,orders]] of Object.entries(plan)) {
  if (only && only !== group) continue;
  const dir = fresh(join(root,group));
  const data = fixture(group, join(dir,'sources'));
  const seedProfile = fresh(join(dir,'seed'));
  console.log('seed',group,new Date().toISOString());
  await seed({...base,profile:seedProfile},data);
  const schedule = mode === 'timing' ? orders.split(' ') : [mode === 'aa' ? 'AA' : study ? 'AB' : 'A'];
  for (const [i,order] of schedule.entries()) {
    const pair = {group,index:i+1,order,mode,version,arms:[]};
    const start = Date.now();
    for (const [j,arm] of [...order].entries()) {
      console.log(group,i+1,order,j+1,arm,new Date().toISOString());
      const profile = cloneProfile(seedProfile,join(dir,[mode,i+1,j+1,arm].join('-')),data);
      const result = await runArm({...base,profile},data,arm,diagnostic);
      if (diagnostic && group === 'small') {
        result.noncanonicalMatches = await boundary({...base,profile},data,arm);
      }
      save(join(profile,'summary.json'),result);
      pair.arms.push(result);
      assert(Date.now()-start<1800000 && Date.now()-begin<14400000, 'time budget exceeded');
    }
    if (study) {
      const [a,b] = pair.arms;
      for (const phase of ['first','warm','rapid']) {
        assert.deepEqual(a[phase].viewport,b[phase].viewport);
        assert.equal(a[phase].visibleSha256,b[phase].visibleSha256);
        assert.equal(a[phase].firstCells,b[phase].firstCells);
      }
      assert.equal(a.selectionExportSha256,b.selectionExportSha256);
    }
    save(join(dir,'pair-'+(i+1)+'.json'),pair);
  }
}
