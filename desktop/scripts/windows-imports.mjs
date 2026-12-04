// Windows PE import check for the installer payload.
//
// spektralab-host.exe is linked with -static (see engine/build-windows.ps1 and
// engine/build-windows-cross.sh) so its own import table is only Windows
// system DLLs. The installer also ships other binaries — onnxruntime.dll,
// node.exe, and the VC++ runtime those need — and a DLL that one of them
// imports has to be either a Windows system DLL or a file in the payload.
// v3.0.0 shipped a host that imported libgcc_s_seh-1.dll, libstdc++-6.dll,
// libwinpthread-1.dll, libgomp-1.dll and libdl.dll, and none of those files.
//
// The host allow-list is the same expression as build-windows-cross.sh.
// The payload check is wider on purpose. Measured 2026-12-03:
//   node.exe v24.23.0 win-x64 (sha256 1a86b01b…) imports ADVAPI32, CRYPT32,
//   dbghelp, IPHLPAPI, KERNEL32, ole32, SHELL32, USER32, USERENV, WINMM, WS2_32
//   and no VC++ runtime.
//   onnxruntime.dll from Microsoft.ML.OnnxRuntime.DirectML 1.24.4
//   (sha256 e7eedec6…) imports the CPU build's set plus ole32, OLEAUT32,
//   d3d12, dxgi, dxcore and DirectML.dll.
//   DirectML.dll 1.15.4 (sha256 9c9e6d82…) imports d3d12 and api-ms-win-core-*.
// api-ms-win-core-* is a Windows API set, not a CRT forwarder, so the host
// expression (api-ms-win-crt-* only) is too narrow for the payload. The VC++
// DLLs and DirectML.dll are not system DLLs: they have to be in the payload.
// d3d12, dxgi and dxcore ship with Windows.

import { execFileSync } from 'node:child_process';
import { cpSync, existsSync, readdirSync, readFileSync } from 'node:fs';
import { basename, join } from 'node:path';

/** Same expression as engine/build-windows-cross.sh and engine/build-windows.ps1. */
export const HOST_SYSTEM_DLL =
  '^(kernel32|shell32|shlwapi|winmm|ws2_32|msvcrt|ucrtbase|advapi32|user32|ole32|bcrypt|api-ms-win-crt-[a-z0-9-]+)\\.dll$';

// OS DLLs, not redistributables. vcruntime140 / msvcp140 / libstdc++ are absent
// on purpose: those are payload files. vulkan-1.dll is absent too — volk loads
// it, and a link-time import is the cross build's failure.
const SYSTEM_DLLS = new Set([
  'advapi32.dll', 'authz.dll', 'avrt.dll', 'bcrypt.dll', 'cabinet.dll',
  'cfgmgr32.dll', 'clbcatq.dll', 'combase.dll', 'comctl32.dll', 'comdlg32.dll',
  'credui.dll', 'crypt32.dll', 'cryptbase.dll', 'd3d12.dll', 'dbghelp.dll', 'dhcpcsvc.dll',
  'dhcpcsvc6.dll', 'dnsapi.dll', 'dwmapi.dll', 'dxcore.dll', 'dxgi.dll', 'gdi32.dll', 'gdiplus.dll',
  'hid.dll', 'imagehlp.dll', 'imm32.dll', 'iphlpapi.dll', 'kernel32.dll',
  'kernelbase.dll', 'mpr.dll', 'msvcrt.dll', 'mswsock.dll', 'ncrypt.dll',
  'netapi32.dll', 'normaliz.dll', 'nsi.dll', 'ntdll.dll', 'ole32.dll',
  'oleacc.dll', 'oleaut32.dll', 'opengl32.dll', 'powrprof.dll', 'propsys.dll',
  'psapi.dll', 'rpcrt4.dll', 'sechost.dll', 'secur32.dll', 'setupapi.dll',
  'shcore.dll', 'shell32.dll', 'shlwapi.dll', 'sspicli.dll', 'ucrtbase.dll',
  'urlmon.dll', 'user32.dll', 'userenv.dll', 'uxtheme.dll', 'version.dll',
  'winhttp.dll', 'wininet.dll', 'winmm.dll', 'winscard.dll', 'wintrust.dll',
  'wldap32.dll', 'ws2_32.dll', 'wsock32.dll', 'wtsapi32.dll',
]);

const API_SET = /^(api|ext)-ms-win-[a-z0-9-]+\.dll$/i;

export function isWindowsSystemDll(name) {
  const key = String(name).toLowerCase();
  return SYSTEM_DLLS.has(key) || API_SET.test(key);
}

function need(buf, offset, size) {
  if (offset < 0 || size < 0 || offset + size > buf.length) {
    throw new Error(`PE truncated at ${offset}`);
  }
}

function u16(buf, offset) {
  need(buf, offset, 2);
  return buf.readUInt16LE(offset);
}

function u32(buf, offset) {
  need(buf, offset, 4);
  return buf.readUInt32LE(offset);
}

function sectionsOf(buf) {
  if (buf.length < 0x40 || buf.toString('ascii', 0, 2) !== 'MZ') throw new Error('not a PE');
  const lfanew = u32(buf, 0x3c);
  need(buf, lfanew, 24);
  if (buf.toString('ascii', lfanew, lfanew + 4) !== 'PE\0\0') throw new Error('not a PE');
  const sectionCount = u16(buf, lfanew + 6);
  const optionalSize = u16(buf, lfanew + 20);
  const optional = lfanew + 24;
  need(buf, optional, optionalSize);
  const magic = u16(buf, optional);
  let directories;
  let directoryCount;
  if (magic === 0x20b) {
    directoryCount = u32(buf, optional + 108);
    directories = optional + 112;
  } else if (magic === 0x10b) {
    directoryCount = u32(buf, optional + 92);
    directories = optional + 96;
  } else {
    throw new Error(`unknown PE magic ${magic.toString(16)}`);
  }
  const sections = [];
  const first = optional + optionalSize;
  for (let i = 0; i < sectionCount; i++) {
    const at = first + i * 40;
    need(buf, at, 40);
    const virtualSize = u32(buf, at + 8);
    const virtualAddress = u32(buf, at + 12);
    const rawSize = u32(buf, at + 16);
    const rawPointer = u32(buf, at + 20);
    sections.push({ virtualAddress, span: Math.max(virtualSize, rawSize), rawPointer });
  }
  return { directories, directoryCount, sections };
}

function rvaToOffset(sections, rva) {
  for (const section of sections) {
    if (rva >= section.virtualAddress && rva < section.virtualAddress + section.span) {
      return section.rawPointer + (rva - section.virtualAddress);
    }
  }
  throw new Error(`RVA 0x${rva.toString(16)} is not in a section`);
}

function cString(buf, offset) {
  need(buf, offset, 1);
  const end = buf.indexOf(0, offset);
  if (end < 0 || end - offset > 260) throw new Error('DLL name is not a short ASCII string');
  return buf.toString('ascii', offset, end);
}

function directory(buf, parsed, index) {
  if (index >= parsed.directoryCount) return null;
  const at = parsed.directories + index * 8;
  need(buf, at, 8);
  const rva = u32(buf, at);
  const size = u32(buf, at + 4);
  if (rva === 0) return null;
  return { rva, size };
}

/** DLL names from the import table and the delay-import table. */
export function peImportedDlls(buf) {
  const parsed = sectionsOf(buf);
  const names = [];
  const imports = directory(buf, parsed, 1);
  if (imports) {
    let at = rvaToOffset(parsed.sections, imports.rva);
    for (let n = 0; n < 4096; n++) {
      need(buf, at, 20);
      const original = u32(buf, at);
      const stamp = u32(buf, at + 4);
      const forwarder = u32(buf, at + 8);
      const nameRva = u32(buf, at + 12);
      const thunk = u32(buf, at + 16);
      if (original === 0 && stamp === 0 && forwarder === 0 && nameRva === 0 && thunk === 0) break;
      names.push(cString(buf, rvaToOffset(parsed.sections, nameRva)));
      at += 20;
    }
  }
  const delay = directory(buf, parsed, 13);
  if (delay) {
    let at = rvaToOffset(parsed.sections, delay.rva);
    for (let n = 0; n < 4096; n++) {
      need(buf, at, 32);
      const attributes = u32(buf, at);
      const nameRva = u32(buf, at + 4);
      const rest = [8, 12, 16, 20, 24, 28].map((delta) => u32(buf, at + delta));
      if (attributes === 0 && nameRva === 0 && rest.every((value) => value === 0)) break;
      // Bit 0 set means the fields are RVAs, which is the form binutils and
      // MSVC have emitted for years. A cleared bit is the VC6 VA form.
      const nameAt = (attributes & 1) !== 0 ? rvaToOffset(parsed.sections, nameRva) : nameRva;
      names.push(cString(buf, nameAt));
      at += 32;
    }
  }
  return names;
}

function walkFiles(root, out) {
  if (!existsSync(root)) return;
  const stack = [root];
  while (stack.length) {
    const dir = stack.pop();
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      if (entry.isSymbolicLink()) continue;
      const path = join(dir, entry.name);
      if (entry.isDirectory()) stack.push(path);
      else if (entry.isFile()) out.push(path);
    }
  }
}

/**
 * @param {string[]} roots directories whose files are the installer payload
 * @returns {{ file: string, importName: string }[]} imports that are neither a
 *   Windows system DLL nor a file in the payload
 */
export function auditWindowsPayload(roots) {
  const files = [];
  for (const root of roots) walkFiles(root, files);
  const payload = new Set(files.map((file) => basename(file).toLowerCase()));
  const problems = [];
  for (const file of files) {
    if (!/\.(exe|dll)$/i.test(file)) continue;
    let imports;
    try {
      imports = peImportedDlls(readFileSync(file));
    } catch (error) {
      problems.push({ file, importName: `(not a readable PE: ${error.message})` });
      continue;
    }
    for (const imported of imports) {
      if (isWindowsSystemDll(imported)) continue;
      if (payload.has(imported.toLowerCase())) continue;
      problems.push({ file, importName: imported });
    }
  }
  return problems;
}

/** Copy DLLs from sourceDir whose names are in `names`. Existing files stay. */
export function copyNamedDlls(names, sourceDir, destDir) {
  if (!sourceDir || !existsSync(sourceDir)) return [];
  const available = new Map();
  for (const entry of readdirSync(sourceDir, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.toLowerCase().endsWith('.dll')) continue;
    available.set(entry.name.toLowerCase(), entry.name);
  }
  const copied = [];
  for (const name of names) {
    const fileName = available.get(String(name).toLowerCase());
    if (!fileName) continue;
    const dest = join(destDir, fileName);
    if (!existsSync(dest)) cpSync(join(sourceDir, fileName), dest);
    copied.push(fileName);
  }
  return copied;
}

/**
 * Re-audit until every import is a system DLL or a payload file, copying
 * missing names out of sourceDir (the VC++ redistributable) when it has them.
 * A MinGW DLL is not in that directory, so a dynamically linked host still fails.
 */
export function satisfyPayloadImports(roots, { sourceDir, destDir, log } = {}) {
  let problems = auditWindowsPayload(roots);
  for (let round = 0; round < 8 && problems.length && sourceDir && destDir; round++) {
    const copied = copyNamedDlls(problems.map((problem) => problem.importName), sourceDir, destDir);
    if (!copied.length) break;
    log?.(copied, sourceDir);
    problems = auditWindowsPayload(roots);
  }
  return problems;
}

export function collectCrtDirectories(root, depth = 0, out = []) {
  if (depth > 8 || !root || !existsSync(root)) return out;
  let entries;
  try {
    entries = readdirSync(root, { withFileTypes: true });
  } catch {
    return out;
  }
  for (const entry of entries) {
    if (!entry.isDirectory() || entry.isSymbolicLink()) continue;
    const path = join(root, entry.name);
    if (/^Microsoft\.VC\d+\.CRT$/i.test(entry.name)) out.push(path);
    else collectCrtDirectories(path, depth + 1, out);
  }
  return out;
}

function versionKey(dir) {
  const match = dir.match(/(\d+\.\d+\.\d+)/);
  return match ? match[1] : '0';
}

/** Newest x64 VC++ CRT directory among those that actually contain vcruntime140.dll. */
export function chooseCrtDirectory(dirs) {
  const x64 = dirs.filter((dir) => /[/\\]x64[/\\]/i.test(dir) && existsSync(join(dir, 'vcruntime140.dll')));
  x64.sort((a, b) => versionKey(a).localeCompare(versionKey(b), undefined, { numeric: true }));
  return x64.at(-1) ?? null;
}

/** Visual Studio's x64 CRT redist on this machine, or null when there isn't one. */
export function findVcCrtDirectory() {
  if (process.platform !== 'win32') return null;
  const found = [];
  const take = (dir) => {
    if (dir) collectCrtDirectories(dir, 0, found);
  };
  const vswhere = join(
    process.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)',
    'Microsoft Visual Studio', 'Installer', 'vswhere.exe');
  if (existsSync(vswhere)) {
    try {
      const root = execFileSync(vswhere, [
        '-latest', '-products', '*', '-requires', 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
        '-property', 'installationPath',
      ], { encoding: 'utf8', windowsHide: true }).trim();
      take(join(root, 'VC', 'Redist', 'MSVC'));
    } catch {
      // The import audit names the DLL that is still missing.
    }
  }
  if (process.env.VCToolsRedistDir) take(process.env.VCToolsRedistDir);
  if (process.env.ProgramFiles) take(join(process.env.ProgramFiles, 'Microsoft Visual Studio'));
  const chosen = chooseCrtDirectory(found);
  if (chosen) return chosen;
  // The redist installer also copies this set into System32. Use it only when
  // the Visual Studio tree isn't there; copyNamedDlls still copies just the
  // names the payload imports, not the rest of System32.
  const system32 = join(process.env.SystemRoot || 'C:\\Windows', 'System32');
  if (existsSync(join(system32, 'vcruntime140.dll'))) return system32;
  return null;
}
