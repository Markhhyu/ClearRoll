#!/usr/bin/env node
// CLI runner for CR-65F-AI-FALLBACK-80D7 independent oracle.
// Round 1: --self-check (runs synthetic positive & counterexample probe matrix, writes to .local-oracle/)
// Round 2: --bundle <path> [--adapter <path>] [--out <dir>] (verifies candidate bundle against frozen gates)

import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  BASELINE_COMMIT,
  TASK_ID,
  evaluateFallbackAcceptance,
  scanPrivacyLeaks,
} from './verifier.mjs';
import {
  COUNTEREXAMPLE_MUTANTS,
  PROBE_CATALOG,
  createSimulatedHostDriver,
  executeProbes,
} from './probes.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(HERE, '../../../../..');
const DEFAULT_OUT = resolve(REPO_ROOT, '.local-oracle');

function parseArgs(argv) {
  const opts = { selfCheck: false, bundle: null, adapter: null, out: DEFAULT_OUT };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--self-check') opts.selfCheck = true;
    else if (a === '--bundle') opts.bundle = argv[++i];
    else if (a === '--adapter') opts.adapter = argv[++i];
    else if (a === '--out') opts.out = resolve(argv[++i]);
  }
  return opts;
}

function runSelfCheck(outDir) {
  const positives = [];
  for (const posMode of ['compliant', 'compliant_legacy_unknown_hit']) {
    const bundle = executeProbes(createSimulatedHostDriver(posMode), { candidate_commit: posMode });
    const evalRes = evaluateFallbackAcceptance(bundle);
    positives.push({
      mode: posMode,
      verdict: evalRes.verdict,
      ok: evalRes.ok,
      probes_executed: evalRes.probes_executed.length,
      functional_failures: evalRes.functional_failures,
      evidence_failures: evalRes.evidence_failures,
    });
  }

  const counterexamples = [];
  for (const m of COUNTEREXAMPLE_MUTANTS) {
    const bundle = executeProbes(createSimulatedHostDriver(m.mode), { candidate_commit: m.mode });
    const evalRes = evaluateFallbackAcceptance(bundle);
    const observedCodes = evalRes.functional_failures.map((f) => f.code);
    const missingExpected = m.expectedCodes.filter((c) => !observedCodes.includes(c));
    counterexamples.push({
      mode: m.mode,
      verdict: evalRes.verdict,
      caught: evalRes.verdict === 'reject_candidate' && missingExpected.length === 0,
      expected_codes: m.expectedCodes,
      observed_codes: [...new Set(observedCodes)],
      missing_expected_codes: missingExpected,
    });
  }

  const allPosOk = positives.every((p) => p.ok && p.verdict === 'accept_candidate');
  const allNegCaught = counterexamples.every((c) => c.caught);
  const report = {
    task_id: TASK_ID,
    baseline_commit: BASELINE_COMMIT,
    round: 'round1_preregistration_selfcheck',
    probe_count: PROBE_CATALOG.length,
    positives_passed: positives.filter((p) => p.ok).length,
    positives_total: positives.length,
    counterexamples_caught: counterexamples.filter((c) => c.caught).length,
    counterexamples_total: counterexamples.length,
    ok: allPosOk && allNegCaught,
    positives,
    counterexamples,
  };

  const privacy = scanPrivacyLeaks(report);
  if (privacy.length > 0) {
    throw new Error(`Privacy leak detected in self-check report: ${JSON.stringify(privacy)}`);
  }

  mkdirSync(outDir, { recursive: true });
  const jsonPath = resolve(outDir, 'round1-selfcheck.json');
  const mdPath = resolve(outDir, 'round1-selfcheck.md');
  writeFileSync(jsonPath, `${JSON.stringify(report, null, 2)}\n`, 'utf8');

  const lines = [
    `# ${TASK_ID} Round 1 Oracle Self-Check`,
    '',
    `- Baseline: \`${BASELINE_COMMIT}\``,
    `- Probes registered: ${PROBE_CATALOG.length}`,
    `- Positive cases passed: ${report.positives_passed}/${report.positives_total}`,
    `- Counterexamples caught: ${report.counterexamples_caught}/${report.counterexamples_total}`,
    `- Overall: **${report.ok ? 'PASS' : 'FAIL'}**`,
    '',
    '## Counterexample Discriminating Power',
    '',
    '| Mutant | Verdict | Caught | Observed Codes |',
    '| --- | --- | --- | --- |',
    ...counterexamples.map((c) => `| \`${c.mode}\` | \`${c.verdict}\` | ${c.caught ? 'YES' : 'NO'} | ${c.observed_codes.join(', ')} |`),
    '',
  ];
  writeFileSync(mdPath, lines.join('\n'), 'utf8');
  console.log(JSON.stringify({ ok: report.ok, positives: `${report.positives_passed}/${report.positives_total}`, counterexamples: `${report.counterexamples_caught}/${report.counterexamples_total}`, out: '.local-oracle/round1-selfcheck.json' }));
  process.exitCode = report.ok ? 0 : 1;
}

function runBundleVerification(bundlePath, adapterPath, outDir) {
  const raw = JSON.parse(readFileSync(resolve(bundlePath), 'utf8'));
  const fieldMap = adapterPath ? JSON.parse(readFileSync(resolve(adapterPath), 'utf8')) : {};
  const result = evaluateFallbackAcceptance(raw, fieldMap);
  mkdirSync(outDir, { recursive: true });
  writeFileSync(resolve(outDir, 'candidate-verdict.json'), `${JSON.stringify(result, null, 2)}\n`, 'utf8');
  console.log(JSON.stringify({ verdict: result.verdict, ok: result.ok, functional_failures: result.functional_failures.length, evidence_failures: result.evidence_failures.length }));
  process.exitCode = result.ok ? 0 : 1;
}

const opts = parseArgs(process.argv.slice(2));
if (opts.bundle) {
  runBundleVerification(opts.bundle, opts.adapter, opts.out);
} else {
  runSelfCheck(opts.out);
}
