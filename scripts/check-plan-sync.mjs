// Advisory only. The index is the proposed commit, including partial staging.
// CI runs in a clean checkout of the PR merge result or the pushed tip.
import { execFileSync } from 'node:child_process';
import { appendFileSync, readFileSync, writeFileSync } from 'node:fs';
import { posix, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const product = {
  name: '产品',
  ledger: ['PRODUCT', 'QUALITY', 'RESEARCH', 'LEGACY'].map(name => 'docs/ledger/' + name + '.md'),
  plan: 'docs/product/ROADMAP-5.md',
  evidence: ['docs/product/PHOTO-WORKFLOW-5.md', 'docs/ledger/DELIVERY.md'],
};
const research = {
  name: '研究',
  ledger: ['docs/imaging-next/WORK.md', 'docs/imaging-next/BOARD.md'],
  plan: 'docs/imaging-next/REVISION-5.md',
  evidence: [],
};

function relevant(file, line) {
  if (line === research && file.startsWith('engine/tests/imaging_next/')) return true;
  if (/(^|\/)(__tests__|tests?|fixtures|e2e)\/|\/test_[^/]+$|\.(test|spec)\.\w+$/.test(file)) return false;
  if (line === research && /^docs\/imaging-next\/(?!README\.md$|REVISION-\d+\.md$)/.test(file)) return true;
  if (file.endsWith('.md')) return false;
  // Changing the verification contract itself can change what qualifies as accepted.
  if (/^scripts\/(agent-verify|(?:verify|check)-[\w-]+|gen-schema)\.mjs$/.test(file)) return true;
  if (line === research && /^scripts\/(imaging-next|[^/]+-study)\//.test(file)) return true;
  return /^(engine\/|desktop\/(src(-tauri)?|agent)\/|assets\/(FilmStocks|DI)\/|CMakeLists\.txt$)/.test(file);
}

// Never stitch fragments across comments or use the template's examples.
function readDeclaration(note) {
  let comment = false;
  let fence = '';
  for (const line of note.split(/\r?\n/)) {
    if (fence) {
      if (line.trim().startsWith(fence)) fence = '';
      continue;
    }
    if (!comment) {
      fence = line.trimStart().match(/^(?:\x60{3,}|~{3,})/)?.[0] ?? '';
      if (fence) continue;
    }
    if (comment || line.includes('<!--')) {
      for (const marker of line.matchAll(/<!--|--!?>/g)) comment = marker[0] === '<!--';
      continue;
    }
    const field = line.match(/^规划同步[：:](.+)$/);
    if (field) return field[1].trim();
  }
  return '';
}

// A missing note is fine. Only explicit declarations can suppress a reminder.
// Ignore the template and never echo PR text, arbitrary paths or Git diagnostics to Actions.
export function review({ isResearch, files, changed, added, note = '' }) {
  const line = isResearch ? research : product;
  const messages = [];
  const touched = path => changed.includes(path) && added[path]?.some(s => s.trim());
  const ledger = line.ledger.some(touched);
  const plan = touched(line.plan);
  const tasks = changed.filter(f => ![...line.ledger, ...line.evidence, line.plan].includes(f));
  const impact = tasks.some(f => relevant(f, line));
  const declaration = readDeclaration(note);
  const exempt = /^无影响[，,：: ]+[^，,：:\s]/.test(declaration);

  if (impact && !ledger && !exempt) {
    messages.push(line.name + '改动未见对应台账更新。请核对 ' + line.ledger.map(f => posix.basename(f)).join(' / ') +
      ' 的状态、证据、风险与下一步。仅实现细节变化可在 PR 说明原因。');
  }
  if (/^无影响/.test(declaration) && !exempt) messages.push('请在“无影响”后说明依据。');
  if (/台账/.test(declaration) && !ledger && !exempt && !impact) messages.push('声明已同步台账，但未见该线台账新增或修改内容。');
  if (!exempt && !plan && (/总规划/.test(declaration) ||
      tasks.some(f => /^(ARCHITECTURE\.md|API-SPEC-callable-render-service\.md|desktop\/HOST-PROTOCOL\.md|desktop\/src-tauri\/src\/host\.rs|engine\/host\/main\.cpp|desktop\/src\/shared\/protocol\.ts)$/.test(f)))) {
    messages.push('请复核 ' + line.plan + '。架构、阶段依赖或验收标准变化时更新，接口实现细节无需改规划。');
  }
  if (!isResearch && !exempt && declaration.includes('摄影验收') && !touched(product.evidence[0])) {
    messages.push('声明已同步摄影验收，未见 PHOTO-WORKFLOW-5.md 更新。');
  }
  if (!exempt && declaration.includes('跨线')) {
    messages.push('跨线交接请核对另一端的链接和回验结果。待同步时记录原因、承接方和下一步。');
  }

  if (!isResearch && !exempt && declaration.includes('台账')) {
    const rows = line.ledger.flatMap(f => added[f] || []);
    for (const id of new Set(declaration.match(/\b[PQR]-\d+\b/g))) {
      if (!rows.some(row => row.split('|')[1]?.trim() === id)) {
        messages.push('未找到本次更新的 ' + id + ' 台账行。请确认编号和原条目。');
      }
    }
  }
  for (const f of [...line.ledger, line.plan, ...line.evidence]) {
    if (!files.has(f) && changed.includes(f)) messages.push(f + ' 已删除或改名，请同步维护入口。');
    for (const row of added[f] || []) {
      for (const m of row.matchAll(/\]\(([^()\s?#]+)(?:#[^()\s]*)?\)/g)) {
        if (/^(?:[a-z]+:|\/)/i.test(m[1])) continue;
        let link;
        try { link = decodeURIComponent(m[1]); } catch { link = m[1]; }
        const target = posix.normalize(posix.join(posix.dirname(f), link)).replace(/\/$/, '');
        if (!files.has(target) && ![...files].some(path => path.startsWith(target + '/'))) {
          messages.push(f + ' 新增行的相对链接没有对应的 Git 路径，请核对文件名和暂存范围。');
        }
      }
    }
  }
  return { line: line.name, impact, ledger, plan: Boolean(plan), messages: [...new Set(messages)] };
}

function git(...args) {
  return execFileSync('git', args, {
    encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], maxBuffer: 8 * 1024 * 1024, timeout: 5000,
  });
}

export function inspect({ base, note, event } = {}) {
  const files = new Set(git('ls-files', '-z').split('\0').filter(Boolean));
  const isResearch = event ? (event.pull_request?.base.ref ?? event.ref.replace(/^refs\/heads\//, '')) !== 'main'
    : files.has(research.plan) || files.has(research.ledger[0]);
  const line = isResearch ? research : product;
  const from = [];
  if (event) {
    // For PRs compare the base to the synthetic merge, not to the branch tip.
    const before = event.pull_request?.base.sha ?? event.before;
    if (!/^[0-9a-f]{40}$/.test(before) || /^0+$/.test(before)) throw new Error('missing base');
    if (event.pull_request && git('rev-parse', 'HEAD^1').trim() !== before) throw new Error('stale merge');
    from.push(before);
    note = event.pull_request?.body ?? '';
  } else if (base) {
    const ref = git('rev-parse', '--verify', '--end-of-options', base + '^{commit}').trim();
    from.push(git('merge-base', 'HEAD', ref).trim());
  }
  const diff = ['diff', '--cached', '--no-ext-diff', '--no-textconv', '--no-renames'];
  const changed = git(...diff, '--name-only', '-z', ...from, '--').split('\0').filter(Boolean);
  const added = {};
  for (const f of [...line.ledger, line.plan, ...line.evidence]) {
    if (changed.includes(f) && files.has(f)) {
      const patch = git(...diff, '--no-color', '-U0', ...from, '--', f);
      added[f] = patch.split('\n').filter(l => l.startsWith('+') && !l.startsWith('+++ ')).map(l => l.slice(1));
    }
  }
  return review({ isResearch, files, changed, added, note });
}

const hook = '#!/bin/sh\n' +
  '# ClearRoll planning reminders. Keep all other Git hooks intact.\n' +
  'if test -f scripts/check-plan-sync.mjs && git ls-files --error-unmatch -- scripts/check-plan-sync.mjs >/dev/null 2>&1; then\n' +
  '  node scripts/check-plan-sync.mjs || echo "ClearRoll: planning check unavailable (advisory only)" >&2\n' +
  'fi\nexit 0\n';

export function installHook() {
  try {
    git('config', '--get', 'core.hooksPath');
    throw new Error('已有自定义 hooksPath，请手动接入提醒。');
  } catch (error) {
    if (error.status !== 1) throw error;
  }
  const file = git('rev-parse', '--path-format=absolute', '--git-path', 'hooks/pre-commit').trim();
  try {
    writeFileSync(file, hook, { flag: 'wx', mode: 0o755 });
  } catch (error) {
    if (error.code !== 'EEXIST' || readFileSync(file, 'utf8') !== hook) throw new Error('未写入钩子，请检查权限或已有 pre-commit。');
  }
  console.log('已启用本克隆的提交前提醒，未改 Git 配置。');
}

function main(args) {
  if (args[0] === '--install-hook') return installHook();
  const ci = args[0] === '--ci';
  const report = message => console.log(ci ? '::warning title=规划与台账::' + message : '规划提醒 · ' + message);
  try {
    const event = ci ? JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH, 'utf8')) : undefined;
    if (!ci && args.length && !(args[0] === '--base' && args.length === 2)) throw new Error('bad arguments');
    const result = inspect({ base: args[1], event });
    const header = result.line + '线 · 规划与台账（仅提醒）';
    const yes = value => value ? '有' : '无';
    const status = '功能或研究路径改动 ' + yes(result.impact) + '，台账改动 ' + yes(result.ledger) +
      '，总规划改动 ' + yes(result.plan) + '，提醒 ' + result.messages.length + ' 条。';
    console.log(header + ' ' + status);
    result.messages.forEach(report);
    if (ci && process.env.GITHUB_STEP_SUMMARY) {
      appendFileSync(process.env.GITHUB_STEP_SUMMARY, ['### ' + header, '', status, '',
        ...result.messages.map(m => '- ' + m), '', '仅核对文件与声明，结论和验收范围由集成人复核。', ''].join('\n'));
    }
  } catch {
    report('未完成检查，请核对 Git 基线和检出范围，手动复核规划与台账。不会阻断提交或合并。');
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main(process.argv.slice(2));
