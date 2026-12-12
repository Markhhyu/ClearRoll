import assert from 'node:assert/strict';

// Call only on a private copy. The enabled and cleared recipes must both reach disk.
export async function verifyEmbeddedProfile(page, photo, timeout, waitForIdleRender) {
  const open = async () => {
    await page.evaluate(async ({ photo, timeout }) => {
      const api = globalThis.__CLEARROLL_TEST__;
      await api.waitForHostReady(timeout);
      await api.openPaths([photo]);
      await api.waitForRender(0, timeout);
    }, { photo, timeout });
    await page.getByTestId('right-rail').getByRole('tab').first().click();
  };
  const toggle = page.getByTestId('camera-profile-embedded');
  const snapshot = async (enabled) => {
    await waitForIdleRender(page, timeout);
    const { setting, report, digest } = await page.evaluate(async () => {
      const api = globalThis.__CLEARROLL_TEST__;
      // Hash the decoded source, independent of preview tier, display and grain.
      const packet = await globalThis.__TAURI_INTERNALS__.invoke('host_request', {
        method: 'render_source', params: { session: api.getState().engineSession, display: 'srgb' },
        timeoutMs: 60_000,
      });
      const size = new DataView(packet).getUint32(0, true);
      const reply = JSON.parse(new TextDecoder().decode(new Uint8Array(packet, 8, size)));
      let pixels = packet.slice(8 + size);
      if (typeof reply._frame_id === 'number') {
        const url = globalThis.__TAURI_INTERNALS__.convertFileSrc(String(reply._frame_id), 'spkframe');
        const response = await fetch(url);
        if (!response.ok) throw new Error('Cannot read shared source frame: ' + response.status);
        pixels = await response.arrayBuffer();
      }
      const image = reply.result?.image;
      if (!reply.ok || !pixels.byteLength || pixels.byteLength !== image?.width * image?.height * 4) {
        throw new Error('No RGBA8 source image: ' + JSON.stringify(reply));
      }
      const hash = await globalThis.crypto.subtle.digest('SHA-256', pixels);
      return {
        setting: api.getFullSidecar().decode.cameraProfile ?? null,
        report: api.getState().cameraProfileReport,
        digest: [...new Uint8Array(hash)].map((v) => v.toString(16).padStart(2, '0')).join(''),
      };
    });
    assert.deepEqual(setting, enabled ? { source: 'embedded' } : null);
    assert.equal(report?.source, 'embedded');
    assert.equal(report.present, true);
    assert.equal(report.requested, enabled);
    assert.equal(report.applied, enabled);
    assert.equal(await toggle.getAttribute('aria-checked'), String(enabled));
    return digest;
  };
  const clickAndSave = async (id, enabled) => {
    const version = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
    await page.getByTestId(id).click({ timeout });
    await page.evaluate(({ version, timeout }) =>
      globalThis.__CLEARROLL_TEST__.waitForRender(version, timeout), { version, timeout });
    await page.waitForFunction(async ({ image, enabled }) => {
      const saved = await globalThis.__TAURI_INTERNALS__.invoke('sidecar_load', { image });
      return saved?.decode && (enabled
        ? saved.decode.cameraProfile?.source === 'embedded' : !('cameraProfile' in saved.decode));
    }, { image: photo, enabled }, { timeout });
    return snapshot(enabled);
  };

  await open();
  const before = await snapshot(false);
  const applied = await clickAndSave('camera-profile-embedded', true);
  assert.notEqual(applied, before, 'Embedded profile left the pixels unchanged');
  await page.reload({ waitUntil: 'domcontentloaded', timeout });
  await page.waitForFunction(() => !!globalThis.__CLEARROLL_TEST__, null, { timeout });
  await open();
  const reopened = await snapshot(true);
  assert.equal(reopened, applied, 'Saved embedded profile did not reproduce its pixels');
  const cleared = await clickAndSave('camera-profile-clear', false);
  assert.equal(cleared, before, 'Clearing the profile did not restore the default pixels');
  return { before, applied, reopened, cleared };
}
