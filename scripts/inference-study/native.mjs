import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { checkSession, threshold, delta, root, sha, start, verified } from './checks.mjs';

const cpuOnly = process.argv[4] === '--cpu-only';
assert(
  process.argv.length === (cpuOnly ? 5 : 4),
  'provide study directory, new output and optional --cpu-only',
);
const home = resolve(process.argv[2]);
const { out, report, save } = start(process.argv[3], 'isnet');
const model = join(root, 'engine/resources_product/segmentation/isnet-general-use.onnx');
const exe = join(home, 'probe.exe');
const pins = {
  ort: {
    'onnxruntime.dll': 'e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40',
    'DirectML.dll': '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1',
  },
  winml: {
    'onnxruntime.dll': 'be92027b29e6336605f481448e62d65eb182e396cffc01251508aa8d027822e4',
    'DirectML.dll': 'f81905a5feb4dfbae53a07da8b82ea9c52103a60a6d69ed747d84101c6b9c7cf',
    'Microsoft.Windows.AI.MachineLearning.dll':
      'a10d8b8ab76ffd8d4a74698413b36aec0d4e6db143f9a9030369839f6097d01b',
  },
};
for (const [name, files] of Object.entries(pins)) {
  for (const [file, hash] of Object.entries(files)) verified(join(home, name, file), hash);
}
report.runtimes = pins;
report.model = '60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a';
verified(model, report.model);
report.probe = sha(readFileSync(exe));
for (const key of Object.keys(process.env))
  if (/^(SPK_|SPEKTRA|CLEARROLL_ORT)/i.test(key)) delete process.env[key];
const call = (name, ...args) =>
  JSON.parse(
    execFileSync(exe, [join(home, name), ...args], {
      cwd: out,
      windowsHide: true,
      encoding: 'utf8',
      timeout: 90000,
      maxBuffer: 65536,
      stdio: ['ignore', 'pipe', 'inherit'],
    }),
  );
report.scope = cpuOnly ? 'cpu-only' : 'windows';
if (!cpuOnly) {
  report.catalog = call('winml', 'catalog');
  assert.equal(report.catalog.hresult, 0);
  assert(report.catalog.providers.every((p) => p.name && [0, 1, 2].includes(p.state)));
}
const area = 1024 ** 2;
const input = new Float32Array(3 * area);
// Deterministic nonuniform CHW signal. No photograph, preprocessor or matte postprocessing.
for (let i = 0; i < area; i++) {
  const x = i % 1024,
    y = i >> 10;
  const disc = (x - 470) ** 2 + (y - 500) ** 2 < 295 ** 2;
  const small = (x - 853) ** 2 + (y - 755) ** 2 < 48 ** 2;
  const texture = ((i * 17 + y * 13) % 255) / 255 - 0.5;
  for (let c = 0; c < 3; ++c) {
    const signal = disc ? 0.42 - 0.17 * c : small ? 0.4 : -0.4 + (0.25 * x) / 1024;
    input[c * area + i] = signal + 0.1 * texture;
  }
}
const source = join(out, 'input.f32');
writeFileSync(source, input);
report.input = sha(input);
const cpu = {},
  seen = {};
for (const mode of cpuOnly ? ['cpu'] : ['cpu', 'dml', 'auto', 'strict', 'bad-device', 'bad-shape']) {
  // Two A/B pairs for the normal providers. One pair for the controls.
  const sequence = ['cpu', 'dml'].includes(mode) ? ['ort', 'winml', 'ort', 'winml'] : ['ort', 'winml'];
  for (const name of sequence) {
    const target = join(out, report.rows.length + '.f32');
    const result = call(name, mode, model, source, target);
    checkSession(mode, result);
    const row = { name, mode, ...result };
    if (mode !== 'strict') {
      assert.equal(result.version, name === 'ort' ? '1.24.4' : '1.30.1');
      const data = readFileSync(target);
      assert.equal(data.length, area * 8);
      const first = new Float32Array(data.buffer, data.byteOffset, area);
      const repeat = new Float32Array(data.buffer, data.byteOffset + area * 4, area);
      assert.equal(delta(first, repeat).changed, 0, 'unstable repeated inference');
      row.hash = sha(first);
      const key = name + '/' + result.runs[0].provider;
      assert.equal((seen[key] ??= row.hash), row.hash, 'fallback or new session changed output');
      if (mode === 'cpu') cpu[name] = first;
      row.vsLocalCPU = delta(cpu[name], first);
      row.vsOriginalCPU = delta(cpu.ort, first);
      row.threshold = threshold(cpu.ort, first);
    }
    report.rows.push(row);
    save();
    console.log(name, mode, result.initial, result.runs?.[0].provider, row.vsOriginalCPU?.maxAbs);
  }
}
assert.equal(report.rows.length, cpuOnly ? 4 : 16);
report.status = 'measured';
save();
