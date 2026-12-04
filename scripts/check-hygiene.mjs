#!/usr/bin/env node
// Repository hygiene & privacy guardrail.
// Catches accidental commits of machine-local paths, hostnames, private files,
// or high-confidence secret tokens before they land in the public repository.
// Usage: node scripts/check-hygiene.mjs [--root <dir>]

import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const FORBIDDEN_FILES = [
  { name: 'machine-local-agents', re: /(^|\/)AGENTS\.local\.md$/i },
  { name: 'dotenv-file', re: /(^|\/)\.env(\..+)?$/i, allow: /\.env\.example$/i },
  { name: 'private-key-file', re: /\.(pem|key|pfx|p12|jks|keystore|kdbx)$/i },
];

const SKIP_CONTENT_RE = [
  /^desktop\/package-lock\.json$/,
  /^desktop\/src-tauri\/Cargo\.lock$/,
  /^license\//,
  /^engine\/third_party\//,
  /^engine\/resources\//,
  /^engine\/resources_product\//,
  /^desktop\/agent\/licenses\//,
  /^windows_UI\/dependencies\//,
  /^scripts\/check-hygiene\.mjs$/,
  /^scripts\/guardrails\.test\.mjs$/,
  /\.(png|jpg|jpeg|webp|ico|icns|svg|ttf|otf|woff2|bin|cube|lut3d|onnx|icc|zip|exe|dll)$/i,
];

const CONTENT_RULES = [
  {
    name: 'github-token',
    re: /\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b/,
  },
  {
    name: 'cloud-or-ai-secret',
    re: /\b(?:AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{24,})\b/,
  },
  {
    name: 'private-key-block',
    re: /-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----/,
  },
  {
    name: 'windows-hostname',
    re: /\b(?:DESKTOP|LAPTOP)-[A-Z0-9]{5,}\b/,
  },
  {
    name: 'maintainer-local-path',
    re: /(?:deepseekHerness|SpektraLab-win[\\/]|SpektraLab-work|SpektraLab-src|evanfan005-bit)/i,
  },
  {
    name: 'real-windows-user-path',
    re: /C:[\\/]+Users[\\/]+(?!me\b|you\b|user\b|runneradmin\b|<)[A-Za-z0-9._-]+/i,
    skipTests: true,
  },
  {
    name: 'local-proxy-port',
    re: /127\.0\.0\.1:(?:17890|7890|10809)\b/,
  },
];

const TEST_FILE_RE = /(?:^|\/)(?:tests?|__tests__|fixtures)\/|\.(?:test|spec)\.[A-Za-z0-9]+$/i;

export function scanContent(relPath, content) {
  const findings = [];
  if (SKIP_CONTENT_RE.some((re) => re.test(relPath))) return findings;
  const isTest = TEST_FILE_RE.test(relPath);
  const lines = content.split(/\r?\n/);

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    for (const rule of CONTENT_RULES) {
      if (rule.skipTests && isTest) continue;
      if (rule.re.test(line)) {
        findings.push({
          file: relPath,
          line: i + 1,
          rule: rule.name,
          excerpt: line.trim().slice(0, 120),
        });
      }
    }
  }
  return findings;
}

export function scanFileList(relPaths) {
  const findings = [];
  for (const rel of relPaths) {
    for (const rule of FORBIDDEN_FILES) {
      if (rule.re.test(rel) && !(rule.allow && rule.allow.test(rel))) {
        findings.push({ file: rel, line: 0, rule: rule.name, excerpt: 'forbidden tracked file' });
      }
    }
  }
  return findings;
}

export function checkRepository(root) {
  const raw = execFileSync('git', ['-C', root, 'ls-files', '-z'], { encoding: 'utf8' });
  const files = raw.split('\0').filter(Boolean);
  const findings = [...scanFileList(files)];

  for (const rel of files) {
    if (SKIP_CONTENT_RE.some((re) => re.test(rel))) continue;
    let buf;
    try {
      buf = readFileSync(join(root, rel));
    } catch {
      continue;
    }
    // Skip binary files containing NUL bytes in the first 8 KiB.
    if (buf.subarray(0, 8192).includes(0)) continue;
    findings.push(...scanContent(rel, buf.toString('utf8')));
  }

  return { ok: findings.length === 0, scanned: files.length, findings };
}

function main() {
  const idx = process.argv.indexOf('--root');
  const root =
    idx >= 0 && process.argv[idx + 1]
      ? resolve(process.argv[idx + 1])
      : resolve(dirname(fileURLToPath(import.meta.url)), '..');

  const result = checkRepository(root);
  if (!result.ok) {
    console.error(`Hygiene check FAILED (${result.findings.length} issue(s)):`);
    for (const f of result.findings) {
      const loc = f.line ? `${f.file}:${f.line}` : f.file;
      console.error(`  [${f.rule}] ${loc}: ${f.excerpt}`);
    }
    process.exit(1);
  }
  console.log(`Hygiene check OK: scanned ${result.scanned} tracked files, 0 issues.`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
