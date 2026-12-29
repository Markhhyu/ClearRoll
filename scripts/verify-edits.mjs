// Narrow, opt-in native edit regressions. Keep their expectations independent
// of the Python producers: a missing test or an empty loop must fail here.
import { createHash } from 'node:crypto';
import { closeSync, fstatSync, openSync, readFileSync, realpathSync, statSync } from 'node:fs';
import { isAbsolute, join, relative } from 'node:path';

const cases = {
  rejected_edit: ['test_next_edit', 'test_snapshot', 'test_tier_switch'],
  print_geometry: ['live_flip', 'live_shift', 'TIFF16_flip', 'TIFF16_shift'],
  overscan_grid: ['render_linear_print', 'render_view', 'export_frame', 'eviction', 'tier_switch'],
};
const suites = Object.keys(cases);
const nameOf = (id) => 'spk_host_' + id + '_workflow';

export function requiredEdits(files, extra = []) {
  const selected = new Set(extra);
  for (const id of selected) {
    if (!suites.includes(id)) throw new Error('未知编辑回归 ' + id + '，可选 ' + suites.join(', '));
  }
  for (const file of files) {
    if (file.endsWith('.md')) continue;
    const own = suites.find(id => file === 'engine/tests/host_' + id + '.py');
    if (own) selected.add(own);
    else if (file === 'engine/host/mask_handlers.cpp' ||
        /^desktop\/src\/(shared\/(filmEdge|geometry)|state\/geometry|export\/exporter)\./.test(file)) {
      selected.add('print_geometry');
      selected.add('overscan_grid');
    } else if (file === 'CMakeLists.txt' || file === 'engine/CMakeLists.txt' ||
        /^engine\/(src|host|include)\//.test(file) ||
        /^engine\/tests\/host_(proof|smoke|edit_evidence)\.py$/.test(file) ||
        /^scripts\/(agent-verify|verify-edits(\.test)?)\.mjs$/.test(file) ||
        /^desktop\/src\/state\/(session|history|displayRecipe)/.test(file)) {
      for (const id of suites) selected.add(id);
    }
  }
  return suites.filter(id => selected.has(id));
}

function checked(result, label) {
  if (result.status !== 0 || result.error) {
    const detail = result.error || result.stderr.trim() || result.stdout.trim() || 'exit ' + result.status;
    throw new Error(label + ' 执行失败 ' + detail.slice(-500));
  }
  return result.stdout;
}

export function editPlan(root, run, base, extra) {
  const git = (...args) => checked(run('git', args), 'git ' + args[0]);
  samePath(git('rev-parse', '--show-toplevel').trimEnd(), realpathSync(root), 'Git 工作树');
  const rev = (ref) => git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}').trim();
  const head = rev('HEAD');
  const from = git('merge-base', head, rev(base)).trim();
  // Keep the old name of moves/deletions and both sides of unstaged reversals.
  const diff = (...refs) => git('diff', '--no-renames', '--name-only', '-z', ...refs, '--');
  const edits = [diff('--cached', head), diff(), git('ls-files', '--others', '--exclude-standard', '-z')];
  const files = [...new Set([diff(from, head), ...edits].flatMap(s => s.split('\0')).filter(Boolean))].sort();
  return { base: from, head, dirty: edits.some(Boolean), files, required: requiredEdits(files, extra) };
}

function samePath(actual, expected, label) {
  if (!actual || !isAbsolute(actual) || relative(realpathSync(actual), expected) !== '') {
    throw new Error(label + ' 不属于当前工作树或指定构建目录');
  }
}

function hostDigest(host) {
  const fd = openSync(host, 'r');
  try {
    if (!fstatSync(fd).isFile()) throw new Error('宿主不是普通文件');
    return createHash('sha256').update(readFileSync(fd)).digest('hex');
  } finally {
    closeSync(fd);
  }
}

function buildPaths(root, opts) {
  if (!opts.buildDir) throw new Error('原生编辑回归缺少 --build-dir');
  const build = realpathSync(opts.buildDir);
  const cache = readFileSync(join(build, 'CMakeCache.txt'), 'utf8');
  const field = key => cache.match(new RegExp('^' + key + ':INTERNAL=(.*)$', 'm'))?.[1];
  samePath(field('CMAKE_HOME_DIRECTORY'), realpathSync(root), 'CMake 源码');
  samePath(field('CMAKE_CACHEFILE_DIR'), build, 'CMake 缓存');
  const hostDir = join(build, 'engine', 'host');
  const host = join(hostDir, process.platform === 'win32' ? 'clearroll-host.exe' : 'clearroll-host');
  const resources = join(build, 'engine', 'resources');
  if (opts.hostDir) samePath(opts.hostDir, hostDir, '--host-dir');
  samePath(host, host, '宿主');
  samePath(resources, resources, '资源');
  if (!statSync(resources).isDirectory()) throw new Error('缺少原生资源目录');
  return { build, host, resources, hostSha256: hostDigest(host) };
}

function registration(root, opts, paths, id, tests) {
  const found = tests.filter(t => t.name === nameOf(id));
  if (found.length !== 1) throw new Error('应注册一次，实际 ' + found.length);
  const {command = [], properties = []} = found[0];
  if (properties.some(p => p.name === 'DISABLED' && p.value)) throw new Error('测试已禁用');
  const [python, script, hostFlag, host, resourceFlag, resources] = command;
  if (command.length !== 6 || hostFlag !== '--host' || resourceFlag !== '--resources'
      || !isAbsolute(python) || !statSync(python).isFile()) throw new Error('CTest 注册命令或解释器无效');
  if (opts.python) samePath(python, realpathSync(opts.python), 'Python');
  samePath(script, join(realpathSync(root), 'engine', 'tests', 'host_' + id + '.py'), '回归脚本');
  samePath(host, paths.host, 'CTest 宿主');
  samePath(resources, paths.resources, 'CTest 资源');
  return command;
}

export function nativeResult(id, paths, output) {
  // An embedded receipt alone is insufficient: CTest can still skip a test
  // after seeing its output or classify a failed command as a success.
  const name = nameOf(id);
  const status = output.split(/\r?\n/).find(line => /^\s*1\/1 Test\s+#\d+:/.test(line) && line.includes(name));
  if (status?.includes('***Skipped')) throw new Error('CTest 已跳过本项，回执无效');
  if (status?.includes('Not Run')) throw new Error('CTest 未运行本项');
  const passed = new RegExp('^\\s*1/1 Test\\s+#\\d+: ' + name + '\\s+\\.*\\s*Passed\\s', 'm');
  if (!passed.test(output)) throw new Error('未完成指定 CTest，可能为零用例、跳过或仅收集');
  const lines = [...output.matchAll(/^\s*\d+: CLEARROLL_EDIT (.+)$/gm)];
  if (lines.length !== 1) throw new Error('缺少本次唯一原生回执');
  const receipt = JSON.parse(lines[0][1]);
  if (receipt.backend !== 'native-vulkan') throw new Error('未运行原生 Vulkan');
  samePath(receipt.host, paths.host, '实际宿主');
  samePath(receipt.resources, paths.resources, '实际资源');
  const done = receipt.cases;
  if (!Array.isArray(done) || done.length !== new Set(done).size || !done.every(x => typeof x === 'string')) {
    throw new Error('子项回执无效');
  }
  const missing = cases[id].filter(x => !done.includes(x));
  if (missing.length) throw new Error('缺少回归子项 ' + missing.join(', '));
  return { backend: receipt.backend, passed: done.length, cases: done };
}

export function verifyEdits(root, opts, run, push) {
  const start = Date.now();
  const base = opts.base ?? 'origin/main';
  const how = ['node scripts/agent-verify.mjs --mode edit', '--base "' + base + '"',
    '--build-dir "' + (opts.buildDir || '<build>') + '"',
    ...(opts.require ?? []).map(id => '--require ' + id)].join(' ');
  let plan;
  try {
    if (opts.mockWeb || opts.liveExe || opts.photo || opts.e2e) {
      throw new Error('edit 只验原生编辑回归。网页模拟和桌面参数请另用 fast 或 full。');
    }
    plan = editPlan(root, run, base, opts.require);
    const selected = plan.required.join(', ') || '无匹配项，未运行原生成像';
    push({ id: 'edit_plan', status: 'PASS', ms: Date.now() - start, metrics: plan, command: null,
      summary: [plan.base.slice(0, 10), '→', plan.head.slice(0, 10), plan.dirty ? '含本地改动' : '已提交',
        '必验', selected, '（仅覆盖原生合成回归，实拍和桌面须另验）'].join(' '), howToVerify: how });
  } catch (err) {
    push({ id: 'edit_plan', status: 'FAIL', ms: Date.now() - start, summary: err.message, command: null, howToVerify: how });
    return;
  }
  if (!plan.required.length) return;

  let paths, tests, problem;
  try {
    paths = buildPaths(root, opts);
    const pattern = '^spk_host_(' + plan.required.join('|') + ')_workflow$';
    const list = run('ctest', ['--test-dir', paths.build, '--show-only=json-v1', '-R', pattern]);
    tests = JSON.parse(checked(list, 'CTest 注册清单')).tests;
  } catch (err) {
    problem = err;
  }
  for (const id of plan.required) {
    const start = Date.now();
    const name = nameOf(id);
    const pattern = '^' + name + '$';
    const command = 'ctest --test-dir "' + (opts.buildDir || '<build>') +
      '" --no-tests=error -V -R "' + pattern + '"';
    const row = { id: name, status: 'FAIL', command: null, howToVerify: command };
    try {
      if (problem) throw problem;
      row.registered = registration(root, opts, paths, id, tests);
      row.command = command;
      const executed = run('ctest', ['--test-dir', paths.build, '--no-tests=error', '-V', '-R', pattern]);
      const result = nativeResult(id, paths, checked(executed, name));
      if (hostDigest(paths.host) !== paths.hostSha256) throw new Error('验证期间宿主构建发生变化，请重新运行');
      row.metrics = { ...paths, ...result };
      row.summary = result.backend + ' 合成输入，' + result.passed + ' 个子项通过 ' + result.cases.join(', ');
      row.status = 'PASS';
    } catch (err) {
      row.summary = (row.command ? '未通过 ' : '未执行 ') + err.message;
    }
    push({ ...row, ms: Date.now() - start });
  }
}
