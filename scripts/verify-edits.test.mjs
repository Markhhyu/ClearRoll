import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, realpathSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { requiredEdits, editPlan, verifyEdits } from './verify-edits.mjs';

const all = ['rejected_edit', 'print_geometry', 'overscan_grid'];
const expected = {
  rejected_edit: ['test_next_edit', 'test_snapshot', 'test_tier_switch'],
  print_geometry: ['live_flip', 'live_shift', 'TIFF16_flip', 'TIFF16_shift'],
  overscan_grid: ['eviction', 'render_linear_print', 'render_view', 'export_frame', 'tier_switch'],
};
const ok = (stdout = '') => ({status: 0, stdout, stderr: ''});

test('edit selection includes shared dependencies, both geometry checks and additive requests', () => {
  const docs = ['docs/product/ROADMAP-5.md'];
  assert.deepEqual(requiredEdits(docs), []);
  assert.deepEqual(requiredEdits([...docs, 'engine/host/mask_handlers.cpp']), all.slice(1));
  assert.deepEqual(requiredEdits(['engine/tests/host_rejected_edit.py']), [all[0]]);
  for (const file of ['engine/src/pipeline/engine.cpp', 'engine/tests/host_smoke.py', 'engine/tests/host_proof.py']) {
    assert.deepEqual(requiredEdits([file]), all);
  }
  assert.deepEqual(requiredEdits(['desktop/src/shared/filmEdge.ts'], [all[0], all[0]]), all);
  assert.throws(() => requiredEdits(docs, ['unknown']));
});

test('edit plan retains the old name of a move, staged, unstaged and new files', () => {
  function git(cmd, args) {
    assert.equal(cmd, 'git');
    const [action] = args;
    if (args.includes('--show-toplevel')) return ok(process.cwd());
    if (action === 'rev-parse') return ok(args.at(-1) === 'HEAD^{commit}' ? 'head' : 'ref');
    if (action === 'merge-base') return ok('from');
    if (action === 'ls-files') return ok('new file\0');
    assert.equal(action, 'diff');
    assert.ok(args.includes('--no-renames') && args.includes('-z'));
    if (args.includes('--cached')) return ok('index\nfile\0');
    if (args.includes('from')) return ok('engine/host/mask_handlers.cpp\0docs/moved.md\0');
    return ok('work tree\0');
  }
  const plan = editPlan(process.cwd(), git, 'origin/main');
  assert.deepEqual(plan.required, all.slice(1));
  assert.equal(plan.dirty, true);
  assert.deepEqual(plan.files, ['docs/moved.md', 'engine/host/mask_handlers.cpp', 'index\nfile', 'new file', 'work tree']);
  assert.throws(() => editPlan(process.cwd(), () => ({status: 1, stderr: 'missing ref'}), 'bad'), /missing ref/);
});

// Simulate the CTest boundary, never execute the fixture files. This checks
// the verifier, not the Vulkan workflows, which have separate real runs.
function fixture(t) {
  const dir = realpathSync(mkdtempSync(join(tmpdir(), 'clearroll edit ')));
  t.after(() => rmSync(dir, {recursive: true, force: true}));
  const root = join(dir, 'checkout');
  const buildDir = join(dir, 'build dir');
  const hostDir = join(buildDir, 'engine', 'host');
  const resources = join(buildDir, 'engine', 'resources');
  const hostName = process.platform === 'win32' ? 'clearroll-host.exe' : 'clearroll-host';
  const host = join(hostDir, hostName);
  const other = join(root, hostName);
  for (const path of [join(root, 'engine', 'tests'), hostDir, resources]) mkdirSync(path, {recursive: true});
  for (const path of [host, other]) writeFileSync(path, 'fixture');
  const cache = join(buildDir, 'CMakeCache.txt');
  writeFileSync(cache, 'CMAKE_HOME_DIRECTORY:INTERNAL=' + root + '\nCMAKE_CACHEFILE_DIR:INTERNAL=' + buildDir);
  const tests = all.map(id => {
    const script = join(root, 'engine', 'tests', 'host_' + id + '.py');
    writeFileSync(script, '');
    return {name: 'spk_host_' + id + '_workflow', command: [process.execPath, script, '--host', host, '--resources', resources]};
  });
  function check({opts, registry = tests, changes = 'engine/src/pipeline/engine.cpp', status, receipt, output, gitRoot = root} = {}) {
    const rows = [], calls = [];
    verifyEdits(root, {buildDir, ...opts}, (cmd, args) => {
      if (cmd === 'git' && args.includes('--show-toplevel')) return ok(gitRoot);
      if (cmd === 'git') return ok(args[0] === 'diff' ? changes + '\0' : args[0] === 'ls-files' ? '' : 'abc');
      assert.equal(cmd, 'ctest');
      calls.push(args);
      if (args.includes('--show-only=json-v1')) return ok(JSON.stringify({tests: registry}));
      assert.ok(args.includes('--no-tests=error') && args.includes('-V'));
      const index = tests.findIndex(x => args.at(-1) === '^' + x.name + '$');
      assert.notEqual(index, -1);
      const evidence = {backend: 'native-vulkan', host, resources, cases: expected[all[index]], ...receipt};
      const stdout = '80: CLEARROLL_EDIT ' + JSON.stringify(evidence) + '\n1/1 Test #80: ' +
        tests[index].name + ' ...   Passed    0.08 sec\n';
      return {...ok(output ? output(stdout) : stdout), ...status};
    }, row => rows.push(row));
    return {rows, calls};
  }
  return {root, hostDir, host, resources, other, cache, tests, check};
}

test('a documentation plan never starts CTest, an explicit request adds exactly one suite', t => {
  const {check} = fixture(t);
  const changes = 'docs/product/ROADMAP-5.md';
  const docs = check({changes, opts: {buildDir: null}});
  assert.equal(docs.calls.length, 0);
  assert.deepEqual(docs.rows[0].metrics.required, []);
  assert.equal(docs.rows[0].status, 'PASS');
  const extra = check({changes, opts: {require: ['rejected_edit', 'rejected_edit']}});
  assert.deepEqual(extra.rows.map(r => r.status), ['PASS', 'PASS']);
  assert.equal(extra.calls.length, 2);
});

test('require complete native results, reject empty, skipped, partial and mock output', t => {
  const {check} = fixture(t);
  const {rows} = check();
  assert.deepEqual(rows.slice(1).map(r => r.metrics.passed), [3, 4, 5]);
  for (const bad of [
    {output: () => '100% tests passed out of 1'},
    {output: () => 'Total Tests: 1'},
    {output: () => 'No tests were found!!!'},
    {output: s => s.replace('Passed', '***Skipped')},
    {output: s => s.replace('Passed', '***Not Run (Disabled)')},
    {output: s => s.slice(s.indexOf('1/1'))},
    {output: s => s + s},
    {status: {status: 1}}, {status: {status: null, error: 'timeout'}},
    {receipt: {backend: 'mock'}}, {receipt: {cases: []}}, {receipt: {cases: ['test_next_edit']}},
    {opts: {mockWeb: true}}, {opts: {buildDir: null}},
  ]) {
    const result = check(bad).rows;
    assert.ok(result.length && result.at(-1).status === 'FAIL', JSON.stringify(bad));
  }
});

test('no substitution for missing and disabled registered workflows', t => {
  const {tests, check} = fixture(t);
  for (const registry of [tests.slice(1), [tests[0], ...tests],
      [{...tests[0], properties: [{name: 'DISABLED', value: true}]}, ...tests.slice(1)]]) {
    const {rows, calls} = check({registry});
    assert.deepEqual(rows.slice(1).map(r => r.status), ['FAIL', 'PASS', 'PASS']);
    assert.equal(rows[1].id, 'spk_host_rejected_edit_workflow');
    assert.equal(rows[1].command, null);
    assert.equal(calls.length, 3);
  }
});

test('a report cannot combine results from two builds at the same location', t => {
  const {host, check} = fixture(t);
  const {rows} = check({output: text => {
    writeFileSync(host, 'rebuilt during verification');
    return text;
  }});
  assert.deepEqual(rows.slice(1).map(row => row.status), ['FAIL', 'FAIL', 'FAIL']);
});

test('verify the checkout, registered script, interpreter, resources and actual native host', t => {
  const {root, hostDir, other, cache, tests, check} = fixture(t);
  const wrongTree = check({gitRoot: hostDir, changes: ''});
  assert.equal(wrongTree.rows[0].status, 'FAIL');
  assert.equal(wrongTree.calls.length, 0);
  for (const i of [0, 1, 3, 5]) {
    const altered = structuredClone(tests);
    altered[0].command[i] = i === 0 ? join(root, 'absent') : other;
    assert.equal(check({registry: altered}).rows[1].status, 'FAIL');
  }
  for (const bad of [{opts: {hostDir: root}}, {opts: {hostDir: join(root, 'absent')}},
      {receipt: {host: other}}, {receipt: {resources: hostDir}}]) {
    assert.equal(check(bad).rows[1].status, 'FAIL');
  }
  writeFileSync(cache, 'CMAKE_HOME_DIRECTORY:INTERNAL=' + hostDir);
  assert.equal(check().calls.length, 0);
  assert.equal(check().rows[1].status, 'FAIL');
});
