import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { review } from './check-plan-sync.mjs';

const code = 'desktop/src/state/session.ts';
const product = 'docs/ledger/PRODUCT.md';
const quality = 'docs/ledger/QUALITY.md';
const roadmap = 'docs/product/ROADMAP-5.md';
const report = 'docs/imaging-next/RESULT.md';
const board = 'docs/imaging-next/BOARD.md';
const work = 'docs/imaging-next/WORK.md';
const check = (changed, note = '', isResearch = false, added = {}) => review({
  changed, note, isResearch,
  files: new Set([...changed, 'AGENTS.md', 'docs/资料.md']),
  added: { ...Object.fromEntries(changed.map(f => [f, ['updated']])), ...added },
}).messages.join('\n');

test('specialist notes, delivery counts and plans do not stand in for a product ledger', () => {
  assert.match(check([code, 'docs/PHOTO-FLOW.md', 'docs/ledger/DELIVERY.md', roadmap]), /未见对应台账/);
  assert.match(check(['engine/src/io/raw_decoder.cpp', product], '', false, { [product]: [' '] }), /未见对应台账/);
  assert.equal(check([code, quality]), '');
  assert.equal(check([code, product, 'docs/product/PHOTO-WORKFLOW-5.md']), '');
});

test('changing verification criteria needs a record even when the roadmap was updated (#488)', () => {
  assert.match(check(['scripts/agent-verify.mjs', 'scripts/verify-edits.mjs', roadmap]), /台账/);
  assert.equal(check(['scripts/verify-edits.test.mjs']), '');
  assert.equal(check(['scripts/check-plan-sync.mjs', quality]), '');
});

test('normal documentation, tests and localization need no extra paperwork', () => {
  assert.equal(check(['desktop/tests/e2e/a.ts', 'desktop/src/a.test.ts', 'engine/tests/a.cpp',
    'assets/i18n/en.json', 'docs/notes.md', 'scripts/check-plan-sync.test.mjs']), '');
  assert.equal(check(['README.md', 'desktop/src/a.spec.tsx', 'engine/tests/test_x.py']), '');
});

test('research reports count as evidence even without code, either research record suffices', () => {
  for (const f of [report, 'engine/tests/imaging_next/controls/check.py', 'scripts/decision-study/group/tool.py', 'engine/tools/imaging_next/x.py']) {
    assert.match(check([f, product], '', true), /研究.*台账/);
    for (const record of [board, work]) assert.equal(check([f, record], '', true), '');
  }
  assert.equal(check(['docs/imaging-next/README.md'], '', true), '');
});

test('architecture decisions ask for review without forcing every fix to edit the roadmap', () => {
  assert.match(check(['engine/host/main.cpp', quality]), /ROADMAP-5/);
  assert.equal(check(['engine/host/main.cpp', quality, roadmap]), '');
  assert.match(check([work], '规划同步：总规划', true), /REVISION-5/);
  assert.match(check([quality], '规划同步：台账，摄影验收'), /PHOTO-WORKFLOW-5/);
  assert.match(check([quality], '规划同步：跨线待同步'), /承接方/);
});

test('only an explicit reason can dismiss the heuristic, not comments or example blocks', () => {
  assert.equal(check([code], '规划同步：无影响，内部变量改名'), '');
  assert.match(check([code], '规划同步：无影响'), /说明依据/);
  assert.match(check([code], '<!--\n规划同步：无影响，示例\n-->'), /未见/);
  assert.match(check([code], '\x60\x60\x60\n规划同步：无影响，示例\n\x60\x60\x60'), /未见/);
  assert.match(check([], '规划同步：台账'), /声明/);
});

test('a declaration must occupy a real line, even with adjacent or unfinished comments', () => {
  assert.match(check([code], '规划<!-- 示例 -->同步：无影响，内部改名'), /未见/);
  assert.match(check([code], '<!--\n规划同步：无影响，示例'), /未见/);
  assert.match(check([code], '~~~text\n规划同步：无影响，示例\n~~~'), /未见/);
  assert.equal(check([code], '<!-- 示例 -->\r\n规划同步：无影响，内部改名'), '');
  assert.equal(check([code], '<!-- 示例 --!>\n规划同步：无影响，内部改名'), '');
});

test('a declared product task must identify an updated row, not just a reference', () => {
  const note = '规划同步：台账 P-07 Q-10';
  const rows = { [product]: ['| P-07 | 另见 Q-10 |'] };
  assert.equal(check([product], note, false, rows), '未找到本次更新的 Q-10 台账行。请确认编号和原条目。');
  assert.equal(check([product, quality], note, false, { ...rows, [quality]: ['| Q-10 | 已更新 |'] }), '');
});

test('relative links are checked in the proposed tree, including unicode, directory and fragment links', () => {
  const ok = '[规则](../../AGENTS.md#section) [目录](../../docs/) [资料](../%E8%B5%84%E6%96%99.md) [外链](https://example.org) [同页](#id)';
  assert.equal(check([product], '', false, { [product]: [ok] }), '');
  assert.match(check([product], '', false, { [product]: ['[缺项](../missing.md)'] }), /相对链接/);
  assert.match(review({ isResearch: false, files: new Set(), changed: [product], added: {} }).messages[0], /删除/);
});

// Exercise a real Git index and hook without a commit, author identity or network.
function fixture(t) {
  const cwd = mkdtempSync(join(tmpdir(), 'clearroll-plan-'));
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  const env = { ...process.env, GIT_CONFIG_GLOBAL: join(cwd, 'empty-config'), GIT_CONFIG_NOSYSTEM: '1' };
  for (const key of ['GIT_INDEX_FILE', 'GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR']) delete env[key];
  const run = (cmd, ...args) => execFileSync(cmd, args, { cwd, env, encoding: 'utf8', stdio: 'pipe' });
  const git = (...args) => run('git', ...args);
  const script = 'scripts/check-plan-sync.mjs';
  const node = (...args) => run(process.execPath, script, ...args);
  git('init', '-q');
  for (const folder of ['scripts', 'desktop/src/state', 'docs/ledger', 'docs/imaging-next']) mkdirSync(join(cwd, folder), { recursive: true });
  copyFileSync(new URL('./check-plan-sync.mjs', import.meta.url), join(cwd, script));
  git('add', script);
  return { cwd, git, node, env };
}

test('local pre-commit runs, ignores unstaged ledger edits and leaves the index alone', t => {
  const { cwd, git, node, env } = fixture(t);
  writeFileSync(join(cwd, code), 'changed');
  writeFileSync(join(cwd, product), '| P-01 | edited |');
  git('add', code);
  const before = git('write-tree');
  assert.match(node(), /未见对应台账/);
  node('--install-hook');
  node('--install-hook');
  const result = spawnSync('git', ['hook', 'run', 'pre-commit'], { cwd, encoding: 'utf8', env });
  assert.equal(result.status, 0);
  assert.match(result.stderr + result.stdout, /未见对应台账/);
  assert.equal(git('write-tree'), before);
  git('add', product);
  assert.match(node(), /提醒 0 条/);
  assert.match(node('--base', 'missing-base'), /未完成检查/);
});

test('installer refuses an existing hook and custom hooksPath', t => {
  const { cwd, git, node } = fixture(t);
  const hook = join(cwd, '.git/hooks/pre-commit');
  writeFileSync(hook, 'original');
  assert.throws(() => node('--install-hook'));
  assert.equal(readFileSync(hook, 'utf8'), 'original');
  git('config', '--local', 'core.hooksPath', 'elsewhere');
  assert.throws(() => node('--install-hook'));
});

test('CI uses push before, emits an annotation and summary, and degrades visibly without a base', t => {
  const { cwd, git, node, env } = fixture(t);
  const before = git('write-tree').trim();
  writeFileSync(join(cwd, report), 'results');
  git('add', report);
  env.GITHUB_EVENT_PATH = join(cwd, 'event.json');
  env.GITHUB_STEP_SUMMARY = join(cwd, 'summary.md');
  writeFileSync(env.GITHUB_EVENT_PATH, JSON.stringify({ ref: 'refs/heads/research/imaging-next', before }));
  assert.match(node('--ci'), /::warning .+研究改动/);
  assert.match(readFileSync(env.GITHUB_STEP_SUMMARY, 'utf8'), /提醒 1 条/);
  writeFileSync(env.GITHUB_EVENT_PATH, '{}');
  assert.match(node('--ci'), /::warning .+未完成检查/);
});
