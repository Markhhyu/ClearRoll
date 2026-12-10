import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

function tiffPixelsAndProfile(path) {
  const file = readFileSync(path);
  if (file.toString('hex', 0, 4) !== '49492a00') throw new Error('Expected a little-endian TIFF');
  const ifd = file.readUInt32LE(4);
  const count = file.readUInt16LE(ifd);
  const tags = new Map();
  for (let i = 0; i < count; i++) {
    const at = ifd + 2 + i * 12;
    tags.set(file.readUInt16LE(at), {
      count: file.readUInt32LE(at + 4), value: file.readUInt32LE(at + 8),
    });
  }
  const start = tags.get(273), size = tags.get(279), icc = tags.get(34675);
  if (tags.get(259)?.value !== 1 || start?.count !== 1 || size?.count !== 1 || !icc?.count) {
    throw new Error('Expected an uncompressed single-strip TIFF with an ICC profile');
  }
  const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');
  const profile = Buffer.from(file.subarray(icc.value, icc.value + icc.count));
  // Little CMS timestamps each generated ICC when writing the export.
  profile.fill(0, 24, 36);
  return {
    pixels: sha(file.subarray(start.value, start.value + size.value)),
    icc: sha(profile),
  };
}

/** Observe the native WCS result and check that a viewport gamut change
 * stays separate from the explicitly requested proof/export transform. */
export async function verifyDisplayProfile(page, photo, folders, timeout) {
  const before = await page.evaluate(async ({ photo, timeout }) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const profile = await globalThis.__TAURI_INTERNALS__.invoke('display_profile');
    if (!profile.monitor || !['icc', 'missing', 'invalid'].includes(profile.profile?.status)) {
      throw new Error(`Could not read the current Windows display: ${JSON.stringify(profile)}`);
    }
    if (profile.profile.status === 'icc' && !/^[a-f0-9]{64}$/.test(profile.profile.sha256)) throw new Error('Invalid ICC fingerprint');
    await bridge.waitForHostReady(timeout);
    bridge.setSettings({ previewGamut: 'srgb' });
    await bridge.openPaths([photo]);
    await bridge.waitForRender(0, timeout);
    const version = bridge.getState().imageVersion;
    bridge.setProcessVersion(2);
    await bridge.waitForRender(version, timeout);
    return profile;
  }, { photo, timeout });

  const take = (dir) => page.evaluate(async (dir) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const invoke = globalThis.__TAURI_INTERNALS__.invoke;
    const session = bridge.getState().engineSession;
    const args = { session, tier: 'full', process_version: 2, generation: 1, long_edge: 240,
      proof_long_edge: 240, format: 'tiff16', color_space: 'display-p3', display: 'srgb' };
    const packet = await invoke('host_request', { method: 'render_proof', params: args, timeoutMs: 60_000 });
    const metadata = new DataView(packet);
    const headerLength = metadata.getUint32(0, true);
    const header = JSON.parse(new TextDecoder().decode(new Uint8Array(packet, 8, headerLength)));
    const data = packet.slice(8 + headerLength);
    if (!header.ok || data.byteLength !== header.result.image.width * header.result.image.height * 4) {
      throw new Error(`No fixed-target proof payload: ${JSON.stringify(header)}`);
    }
    const hash = await globalThis.crypto.subtle.digest('SHA-256', data);
    const proof = [...new Uint8Array(hash)].map((byte) => byte.toString(16).padStart(2, '0')).join('');
    const tiff = await bridge.exportCurrent({ dir, format: 'tiff', bitDepth: 16, longEdge: 240, colorSpace: 'Display P3' });
    if (tiff.kind !== 'written') throw new Error(`Export failed: ${JSON.stringify(tiff)}`);
    return { proof, path: tiff.path, width: tiff.width, height: tiff.height, display: bridge.getState().print?.colorSpace };
  }, dir);

  const srgb = await take(folders[0]);
  await page.evaluate(() => {
    globalThis.__CLEARROLL_TEST__.setSettings({ previewGamut: 'display-p3' });
    globalThis.dispatchEvent(new Event('focus'));
  });
  await page.waitForFunction(() => {
    const display = globalThis.__CLEARROLL_TEST__.getState().print?.colorSpace?.toLowerCase();
    return display === 'display-p3' || display === 'display p3';
  }, null, { timeout });
  const p3 = await take(folders[1]);
  const a = tiffPixelsAndProfile(srgb.path), b = tiffPixelsAndProfile(p3.path);
  if (p3.proof !== srgb.proof || a.pixels !== b.pixels || a.icc !== b.icc) {
    throw new Error(`Viewport gamut changed the fixed target: ${JSON.stringify({
      proof: p3.proof === srgb.proof, pixels: a.pixels === b.pixels, icc: a.icc === b.icc,
    })}`);
  }
  return { ...before, sizes: [p3.width, p3.height], display: [srgb.display, p3.display],
    proofSha256: p3.proof, tiffPixelsSha256: a.pixels, tiffIccSha256: a.icc };
}
