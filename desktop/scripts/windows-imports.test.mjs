import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve, sep } from 'node:path';
import { test } from 'node:test';
import {
  HOST_SYSTEM_DLL,
  auditWindowsPayload,
  chooseCrtDirectory,
  collectCrtDirectories,
  findVcCrtDirectory,
  isWindowsSystemDll,
  peImportedDlls,
  satisfyPayloadImports,
} from './windows-imports.mjs';
import { registeredVulkanKernels, verifyVulkanShaders } from './vulkan-shaders.mjs';
import { shouldStageHostDll } from './windows-package.mjs';

const repo = resolve(import.meta.dirname, '../..');

// A tiny PE32+ whose import and delay-import tables live in one section.
// The layout is what windows-imports.mjs reads; it is not a loadable image.
function buildPe({ imports = [], delayImports = [] }) {
  const lfanew = 0x80;
  const optional = lfanew + 24;
  const optionalSize = 240;
  const sectionHeader = optional + optionalSize;
  const raw = 0x200;
  const virtual = 0x1000;
  const importBytes = (imports.length + 1) * 20;
  let cursor = importBytes;
  const importNames = imports.map((name) => {
    const at = cursor;
    cursor += Buffer.byteLength(name) + 1;
    return at;
  });
  const delayAt = cursor;
  const delayBytes = delayImports.length ? (delayImports.length + 1) * 32 : 0;
  cursor += delayBytes;
  const delayNames = delayImports.map((name) => {
    const at = cursor;
    cursor += Buffer.byteLength(name) + 1;
    return at;
  });
  const section = Buffer.alloc(cursor);
  imports.forEach((name, index) => {
    const at = index * 20;
    section.writeUInt32LE(virtual + importNames[index], at + 12);
  });
  delayImports.forEach((name, index) => {
    const at = delayAt + index * 32;
    section.writeUInt32LE(1, at); // RVA-based delay descriptor
    section.writeUInt32LE(virtual + delayNames[index], at + 4);
    section.writeUInt32LE(1, at + 8);
  });
  const writeName = (name, at) => section.write(name, at, 'ascii');
  imports.forEach((name, index) => writeName(name, importNames[index]));
  delayImports.forEach((name, index) => writeName(name, delayNames[index]));

  const file = Buffer.alloc(raw + section.length);
  file.write('MZ', 0, 'ascii');
  file.writeUInt32LE(lfanew, 0x3c);
  file.write('PE\0\0', lfanew, 'ascii');
  file.writeUInt16LE(0x8664, lfanew + 4);
  file.writeUInt16LE(1, lfanew + 6);
  file.writeUInt16LE(optionalSize, lfanew + 20);
  file.writeUInt16LE(0x20b, optional);
  file.writeUInt32LE(16, optional + 108);
  const dataDir = optional + 112;
  file.writeUInt32LE(virtual, dataDir + 8);
  file.writeUInt32LE(importBytes, dataDir + 12);
  if (delayImports.length) {
    file.writeUInt32LE(virtual + delayAt, dataDir + 13 * 8);
    file.writeUInt32LE(delayBytes, dataDir + 13 * 8 + 4);
  }
  file.writeUInt32LE(section.length, sectionHeader + 8);
  file.writeUInt32LE(virtual, sectionHeader + 12);
  file.writeUInt32LE(section.length, sectionHeader + 16);
  file.writeUInt32LE(raw, sectionHeader + 20);
  section.copy(file, raw);
  return file;
}

test('reads import and delay-import DLL names', () => {
  const pe = buildPe({
    imports: ['KERNEL32.dll', 'libstdc++-6.dll'],
    delayImports: ['libgomp-1.dll'],
  });
  assert.deepEqual(peImportedDlls(pe), ['KERNEL32.dll', 'libstdc++-6.dll', 'libgomp-1.dll']);
});

test('a file that is not a PE fails closed', () => {
  assert.throws(() => peImportedDlls(Buffer.from('not a pe')), /not a PE/);
});

test('system DLLs cover the host allow-list, node.exe and onnxruntime API sets', () => {
  for (const name of ['kernel32.dll', 'SHELL32.dll', 'bcrypt.dll', 'api-ms-win-crt-runtime-l1-1-0.dll']) {
    assert.equal(isWindowsSystemDll(name), true, name);
  }
  // node.exe v24.23.0 win-x64, beyond the host allow-list.
  for (const name of ['CRYPT32.dll', 'dbghelp.dll', 'IPHLPAPI.DLL', 'USERENV.dll']) {
    assert.equal(isWindowsSystemDll(name), true, name);
  }
  // onnxruntime.dll 1.24.4 imports this API set; the host expression does not name it.
  assert.equal(isWindowsSystemDll('api-ms-win-core-path-l1-1-0.dll'), true);
  // DirectML.dll 1.15.4 and the DirectML onnxruntime.dll import these. They
  // ship with Windows, so they are not payload files.
  for (const name of ['d3d12.dll', 'dxgi.dll', 'dxcore.dll', 'ole32.dll', 'OLEAUT32.dll']) {
    assert.equal(isWindowsSystemDll(name), true, name);
  }
  for (const name of [
    'libstdc++-6.dll', 'libgcc_s_seh-1.dll', 'libwinpthread-1.dll', 'libgomp-1.dll',
    'libdl.dll', 'vulkan-1.dll', 'MSVCP140.dll', 'MSVCP140_1.dll', 'VCRUNTIME140.dll',
    'VCRUNTIME140_1.dll', 'WebView2Loader.dll', 'onnxruntime.dll', 'DirectML.dll',
  ]) {
    assert.equal(isWindowsSystemDll(name), false, name);
  }
});

test('the native build and the cross build share one host allow-list', () => {
  const needle = HOST_SYSTEM_DLL.replaceAll('\\\\', '\\');
  for (const path of ['engine/build-windows-cross.sh', 'engine/build-windows.ps1']) {
    const text = readFileSync(join(repo, path), 'utf8');
    assert.equal(text.includes(needle), true, path);
  }
});

function withTree(run) {
  const root = mkdtempSync(join(tmpdir(), 'spk-imports-'));
  try {
    return run(root);
  } finally {
    assert.ok(resolve(root).startsWith(resolve(tmpdir()) + sep + 'spk-imports-'));
    rmSync(root, { recursive: true });
  }
}

test('v3.0.0 shape: MinGW imports with only the VC runtime staged are rejected', () => {
  withTree((root) => {
    const staging = join(root, 'staging');
    mkdirSync(staging);
    writeFileSync(join(staging, 'clearroll-host.exe'), buildPe({
      imports: [
        'KERNEL32.dll', 'api-ms-win-crt-runtime-l1-1-0.dll',
        'libgcc_s_seh-1.dll', 'libstdc++-6.dll', 'libwinpthread-1.dll',
        'libgomp-1.dll', 'libdl.dll',
      ],
    }));
    for (const name of ['msvcp140.dll', 'msvcp140_1.dll', 'vcruntime140.dll', 'vcruntime140_1.dll']) {
      writeFileSync(join(staging, name), buildPe({ imports: ['KERNEL32.dll'] }));
    }
    const problems = auditWindowsPayload([staging]);
    assert.deepEqual(
      problems.map((problem) => problem.importName).sort(),
      ['libdl.dll', 'libgcc_s_seh-1.dll', 'libgomp-1.dll', 'libstdc++-6.dll', 'libwinpthread-1.dll'],
    );
  });
});

test('a static host and an onnxruntime that has its VC DLLs in the payload pass', () => {
  withTree((root) => {
    const bin = join(root, 'bin');
    const staging = join(root, 'staging');
    mkdirSync(bin);
    mkdirSync(join(staging, 'engine'), { recursive: true });
    writeFileSync(join(bin, 'clearroll-host-x86_64-pc-windows-gnu.exe'), buildPe({
      imports: ['KERNEL32.dll', 'USER32.dll', 'api-ms-win-crt-stdio-l1-1-0.dll'],
    }));
    writeFileSync(join(staging, 'onnxruntime.dll'), buildPe({
      imports: [
        'KERNEL32.dll', 'ADVAPI32.dll', 'api-ms-win-crt-runtime-l1-1-0.dll',
        'api-ms-win-core-path-l1-1-0.dll', 'MSVCP140.dll', 'MSVCP140_1.dll',
        'VCRUNTIME140.dll', 'VCRUNTIME140_1.dll',
      ],
    }));
    // A DLL buried in the engine tree still counts as payload, and is scanned.
    writeFileSync(join(staging, 'engine', 'vcruntime140.dll'), buildPe({ imports: ['KERNEL32.dll'] }));
    for (const name of ['msvcp140.dll', 'MSVCP140_1.dll', 'vcruntime140_1.dll']) {
      writeFileSync(join(staging, name), buildPe({ imports: ['KERNEL32.dll'] }));
    }
    assert.deepEqual(auditWindowsPayload([bin, staging]), []);
  });
});

test('the DirectML runtime passes when DirectML.dll is in the payload', () => {
  withTree((root) => {
    const bin = join(root, 'bin');
    const staging = join(root, 'staging');
    mkdirSync(bin);
    mkdirSync(staging);
    writeFileSync(join(bin, 'clearroll-host.exe'), buildPe({
      imports: ['KERNEL32.dll', 'USER32.dll'],
    }));
    writeFileSync(join(staging, 'onnxruntime.dll'), buildPe({
      imports: [
        'KERNEL32.dll', 'ADVAPI32.dll', 'ole32.dll', 'OLEAUT32.dll',
        'd3d12.dll', 'dxgi.dll', 'dxcore.dll', 'DirectML.dll',
        'MSVCP140.dll', 'MSVCP140_1.dll', 'VCRUNTIME140.dll', 'VCRUNTIME140_1.dll',
        'api-ms-win-crt-runtime-l1-1-0.dll', 'api-ms-win-core-path-l1-1-0.dll',
      ],
    }));
    writeFileSync(join(staging, 'DirectML.dll'), buildPe({
      imports: ['d3d12.dll', 'api-ms-win-core-libraryloader-l1-2-0.dll'],
    }));
    for (const name of ['msvcp140.dll', 'msvcp140_1.dll', 'vcruntime140.dll', 'vcruntime140_1.dll']) {
      writeFileSync(join(staging, name), buildPe({ imports: ['KERNEL32.dll'] }));
    }
    assert.deepEqual(auditWindowsPayload([bin, staging]), []);
  });
});

test('VC runtime closure is copied from a redist directory, MinGW DLLs are not', () => {
  withTree((root) => {
    const staging = join(root, 'staging');
    const redist = join(root, 'redist');
    mkdirSync(staging);
    mkdirSync(redist);
    writeFileSync(join(staging, 'onnxruntime.dll'), buildPe({
      imports: ['KERNEL32.dll', 'MSVCP140.dll'],
    }));
    // msvcp140 itself imports a second redist DLL. libstdc++ is not there.
    writeFileSync(join(redist, 'msvcp140.dll'), buildPe({ imports: ['KERNEL32.dll', 'msvcp140_2.dll'] }));
    writeFileSync(join(redist, 'msvcp140_2.dll'), buildPe({ imports: ['KERNEL32.dll'] }));
    writeFileSync(join(staging, 'clearroll-host.exe'), buildPe({
      imports: ['KERNEL32.dll', 'libstdc++-6.dll'],
    }));
    const copied = [];
    const problems = satisfyPayloadImports([staging], {
      sourceDir: redist,
      destDir: staging,
      log: (names) => copied.push(...names),
    });
    assert.deepEqual(copied.sort(), ['msvcp140.dll', 'msvcp140_2.dll']);
    assert.deepEqual(problems.map((problem) => problem.importName), ['libstdc++-6.dll']);
  });
});

test('the newest x64 CRT directory that contains vcruntime140.dll wins', () => {
  withTree((root) => {
    const older = join(root, 'MSVC', '14.29.30133', 'x64', 'Microsoft.VC142.CRT');
    const newer = join(root, 'MSVC', '14.44.35207', 'x64', 'Microsoft.VC143.CRT');
    const x86 = join(root, 'MSVC', '14.50.0', 'x86', 'Microsoft.VC143.CRT');
    const empty = join(root, 'MSVC', '14.60.0', 'x64', 'Microsoft.VC143.CRT');
    for (const dir of [older, newer, x86, empty]) mkdirSync(dir, { recursive: true });
    for (const dir of [older, newer, x86]) writeFileSync(join(dir, 'vcruntime140.dll'), '');
    assert.equal(chooseCrtDirectory([older, x86, newer, empty]), newer);
    assert.deepEqual(collectCrtDirectories(join(root, 'MSVC')).sort(), [empty, newer, older, x86].sort());
  });
});

test('Linux has no Visual Studio CRT to discover', () => {
  if (process.platform === 'win32') return;
  assert.equal(findVcCrtDirectory(), null);
});

test('registeredVulkanKernels and verifyVulkanShaders catch missing or corrupt SPIR-V binaries', () => {
  const vulkanSource = join(repo, 'engine', 'src', 'gpu', 'vulkan_gpu.cpp');
  const kernels = registeredVulkanKernels(vulkanSource);
  assert.ok(kernels.length > 50, `expected > 50 kernels, got ${kernels.length}`);
  assert.ok(kernels.includes('spk_scanner_backend'));
  assert.ok(kernels.includes('spk_minilab_image_linear_push'));
  assert.ok(kernels.includes('spk_view_grade_compact'));

  const validSpv = Buffer.alloc(20);
  validSpv.writeUInt32LE(0x07230203, 0);

  withTree((root) => {
    const vulkanDir = join(root, 'vulkan');
    mkdirSync(vulkanDir);
    for (const name of kernels) {
      writeFileSync(join(vulkanDir, `${name}.spv`), validSpv);
    }
    const ok = verifyVulkanShaders(vulkanDir, vulkanSource);
    assert.equal(ok.checked, kernels.length);
    assert.deepEqual(ok.missing, []);
    assert.deepEqual(ok.invalid, []);

    rmSync(join(vulkanDir, 'spk_scanner_backend.spv'));
    rmSync(join(vulkanDir, 'spk_scanner_backend_push.spv'));
    writeFileSync(join(vulkanDir, 'spk_view_pack.spv'), Buffer.from('not-spirv'));
    const bad = verifyVulkanShaders(vulkanDir, vulkanSource);
    assert.deepEqual(bad.missing, ['spk_scanner_backend.spv', 'spk_scanner_backend_push.spv']);
    assert.equal(bad.invalid.length, 1);
    assert.ok(bad.invalid[0].startsWith('spk_view_pack.spv'));
  });
});

test('shouldStageHostDll omits ONNX/DirectML in default slim mode and includes them when bundled', () => {
  assert.equal(shouldStageHostDll('onnxruntime.dll'), false);
  assert.equal(shouldStageHostDll('DirectML.dll'), false);
  assert.equal(shouldStageHostDll('directml.dll', { bundleOnnx: false }), false);
  assert.equal(shouldStageHostDll('vcruntime140.dll', { bundleOnnx: false }), true);
  assert.equal(shouldStageHostDll('onnxruntime.dll', { bundleOnnx: true }), true);
  assert.equal(shouldStageHostDll('DirectML.dll', { bundleOnnx: true }), true);
  assert.equal(shouldStageHostDll('clearroll-host.exe', { bundleOnnx: true }), false);
});
