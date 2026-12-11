#!/usr/bin/env node
// Compare Vulkan 1.0 and 1.2 on the PV2 Layer 2 fixtures without a browser.
//
// `live-verify.mjs --suite layer2-spike` is the full gate: it also runs the
// WebGPU leg on a real WebView2. That leg needs a hardware adapter, which an
// automated browser profile may not hand out, so this entry point keeps the
// native half runnable anywhere the spike host exists — and still covers every
// fixture, including the WP-3C range windows, boolean components and local
// clarity.
//
//   node desktop/scripts/layer2-vulkan-check.mjs \
//     --host build/windows-spike/engine/host/clearroll-host.exe \
//     --shaders build/windows-spike/engine/host/layer2-spike
//
// Exits 1 when any case exceeds the 1e-4 gate.

import { runVulkanLayer2Probe } from './layer2-linear-probe.mjs';

const args = process.argv.slice(2);
const value = (name, fallback) => {
  const at = args.indexOf(`--${name}`);
  return at >= 0 && at + 1 < args.length ? args[at + 1] : fallback;
};
const host = value('host', 'build/windows-spike/engine/host/clearroll-host.exe');
const shaders = value('shaders', 'build/windows-spike/engine/host/layer2-spike');
const timeout = Number(value('timeout', '120000'));

if (args.includes('--help') || args.includes('-h')) {
  console.log('usage: node desktop/scripts/layer2-vulkan-check.mjs --host <clearroll-host> --shaders <layer2-spike dir>');
  process.exit(0);
}

const { worst, lines } = runVulkanLayer2Probe(host, shaders, timeout);
for (const line of lines) console.log(line);
console.log(`Vulkan 1.0 vs 1.2 worst ${worst.toExponential(3)} (gate 1e-4)`);
process.exitCode = worst < 1e-4 ? 0 : 1;
