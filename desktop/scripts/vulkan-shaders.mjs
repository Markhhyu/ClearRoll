import { existsSync, readFileSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';

// Little-endian SPIR-V magic header (0x07230203).
const SPIRV_MAGIC = 0x07230203;
const MIN_SPIRV_BYTES = 20;

/**
 * Read base kernels and their generated push-constant variants from the
 * same declarations the engine and CMake use.
 */
export function registeredVulkanKernels(vulkanGpuSourcePath) {
  const source = readFileSync(vulkanGpuSourcePath, 'utf8');
  const tableMatch = source.match(/constexpr\s+KernelSpec\s+kKernels\s*\[\s*\]\s*=\s*\{([\s\S]*?)\};/);
  if (!tableMatch) {
    throw new Error(`could not locate constexpr KernelSpec kKernels[] in ${vulkanGpuSourcePath}`);
  }
  const kernels = [];
  const entryRe = /\{\s*"(spk_[a-z0-9_]+)"\s*,/g;
  for (const match of tableMatch[1].matchAll(entryRe)) {
    kernels.push(match[1]);
  }
  if (!kernels.length) {
    throw new Error(`parsed 0 Vulkan kernel entries from ${vulkanGpuSourcePath}`);
  }
  const bindings = readFileSync(join(dirname(vulkanGpuSourcePath), '../../cmake/VulkanPushBindings.cmake'), 'utf8');
  const variants = new Map();
  for (const [, suffix, name] of bindings.matchAll(/^set\(SPK_(PUSH|COMPACT|MINIMAL)_(spk_\w+)\s/gm)) {
    const profiles = variants.get(name) ?? [];
    profiles.push(suffix.toLowerCase());
    variants.set(name, profiles);
  }
  return kernels.flatMap((kernel) => [kernel, ...(variants.get(kernel.replace(/_image(?:_linear)?$/, '')) ?? [])
    .map((profile) => `${kernel}_${profile}`)]);
}

/**
 * Verify that every registered Vulkan compute kernel has a non-empty,
 * valid SPIR-V `.spv` binary under `<vulkanDir>`.
 */
export function verifyVulkanShaders(vulkanDir, vulkanGpuSourcePath) {
  const kernels = registeredVulkanKernels(vulkanGpuSourcePath);
  const missing = [];
  const invalid = [];

  if (!existsSync(vulkanDir)) {
    return {
      checked: kernels.length,
      missing: kernels.map((name) => `${name}.spv`),
      invalid,
    };
  }

  for (const name of kernels) {
    const file = `${name}.spv`;
    const full = join(vulkanDir, file);
    if (!existsSync(full)) {
      missing.push(file);
      continue;
    }
    const st = statSync(full);
    if (!st.isFile() || st.size < MIN_SPIRV_BYTES) {
      invalid.push(`${file} (size ${st.size} B < ${MIN_SPIRV_BYTES} B)`);
      continue;
    }
    const header = readFileSync(full).subarray(0, 4);
    if (header.length < 4 || header.readUInt32LE(0) !== SPIRV_MAGIC) {
      invalid.push(`${file} (invalid SPIR-V magic)`);
    }
  }

  return { checked: kernels.length, missing, invalid };
}
