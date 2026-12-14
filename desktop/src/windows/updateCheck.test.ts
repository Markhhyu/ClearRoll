import { describe, expect, it, vi } from 'vitest';
import { checkWindowsUpdate, RELEASE_API, selectWindowsRelease } from './updateCheck';
const root = 'https://github.com/Markhhyu/ClearRoll/releases';
const release = (tag = 'v1.0.0', name = 'SpektraLab_1.0.0_x64-setup.exe') => ({ tag_name: tag,
  html_url: `${root}/tag/${tag}`, draft: false, prerelease: false,
  assets: [{ name, browser_download_url: `${root}/download/${tag}/${name}`, size: 1234, state: 'uploaded' }] });
const windows = (v: string, draft = false) => ({ ...release('v' + v, 'SpektraLab_' + v + '_x64-setup.exe'),
  prerelease: v.includes('-'), draft });

describe('Windows release identification', () => {
  it('reports the installed release as current and a newer one as available', () => {
    expect(selectWindowsRelease([release('v1.0.0')], '1.0.0'))
      .toMatchObject({ kind: 'current', version: '1.0.0', asset: 'SpektraLab_1.0.0_x64-setup.exe' });
    expect(selectWindowsRelease([windows('1.1.0'), release('v1.0.0')], '1.0.0'))
      .toMatchObject({ kind: 'available', version: '1.1.0', asset: 'SpektraLab_1.1.0_x64-setup.exe' });
  });
  it('orders patch and minor versions numerically, including prereleases of the same line', () => {
    const candidates = [windows('1.0.1'), windows('1.10.0'), windows('1.2.0-beta.2'), windows('1.2.0-beta.10')];
    expect(selectWindowsRelease(candidates, '1.0.0')).toMatchObject({ kind: 'available', version: '1.10.0' });
    expect(selectWindowsRelease(candidates.slice(2), '1.2.0-beta.2')).toMatchObject({ kind: 'available', version: '1.2.0-beta.10' });
    expect(selectWindowsRelease([...candidates.slice(2), windows('1.2.0')], '1.2.0-beta.10')).toMatchObject({ kind: 'available', version: '1.2.0' });
  });
  it('recognizes the fork-branded installer alongside its checksum', () => {
    const name = 'SpektraLab-Windows-Markhhyu-1.9.5-x64-setup.exe';
    const next = release('v1.9.5', name);
    next.assets.unshift(release('v1.9.5', name + '.sha256').assets[0]!);
    expect(selectWindowsRelease([next], '1.9.4')).toMatchObject({ kind: 'available', version: '1.9.5', asset: name });
  });
  it('recognizes the ClearRoll installer name as well as the older one', () => {
    const name = 'ClearRoll-3.0.0-x64-setup.exe';
    expect(selectWindowsRelease([release('v3.0.0', name)], '2.3.0'))
      .toMatchObject({ kind: 'available', version: '3.0.0', asset: name });
  });
  it('keeps prereleases out of stable clients and rejects invalid version syntax', () => {
    expect(selectWindowsRelease([windows('1.1.0-beta.1')], '1.0.0').kind).toBe('unavailable');
    expect(selectWindowsRelease([release('v1.0.0.0')], '1.0.0').kind).toBe('unavailable');
    expect(selectWindowsRelease([release('nightly')], '1.0.0').kind).toBe('unavailable');
    expect(selectWindowsRelease([], 'broken').kind).toBe('failed');
  });
  it('does not turn a macOS or unsupported-architecture asset into a Windows update', () => {
    for (const name of ['SpektraLab_1.1.0_aarch64.dmg', 'SpektraLab-1.1.0-macos-arm64.zip', 'SpektraLab_1.1.0_x64.zip',
      'SpektraLab_1.1.0_x64-source.zip', 'source.zip'])
      expect(selectWindowsRelease([release('v1.1.0', name)], '1.0.0').kind).toBe('unavailable');
  });
  it('chooses the highest published release, ignoring drafts', () => {
    const result = selectWindowsRelease([release('v1.0.0'), release('v1.2.0'),
      { ...release('v3.0.0'), draft: true }, { ...release('v4.0.0'), prerelease: true }], '1.0.0');
    expect(result).toMatchObject({ kind: 'available', version: '1.2.0' });
    expect(selectWindowsRelease([release('v1.2.0')], '1.2.0').kind).toBe('current');
  });
  it('uses only stable releases at startup even from a prerelease build', () => {
    const stable = release('v4.0.0', 'ClearRoll-4.0.0-x64-setup.exe');
    const beta = { ...release('v4.1.0-beta.1', 'ClearRoll-4.1.0-beta.1-x64-setup.exe'), prerelease: true };
    const candidates = [beta, stable, { ...release('v4.2.0', 'ClearRoll-4.2.0-x64-setup.exe'), draft: true }];
    expect(selectWindowsRelease(candidates, '4.0.0-beta.1', 'stable')).toMatchObject({ kind: 'available', version: '4.0.0' });
    expect(selectWindowsRelease([candidates[0]], '4.0.0-beta.1', 'stable').kind).toBe('unavailable');
  });
  it('only offers the exact native x64 setup executable at startup', () => {
    const legacy = release('v4.0.0', 'ClearRoll-4.0.0-x64.msi');
    const mismatch = release('v4.0.0', 'ClearRoll-3.5.0-x64-setup.exe');
    expect(selectWindowsRelease([legacy, mismatch], '3.5.0', 'stable').kind).toBe('unavailable');
    expect(selectWindowsRelease([legacy], '3.5.0').kind).toBe('available');
  });
  it('requires the release page and installer to belong to the reported tag', () => {
    const candidate = windows('4.0.0');
    expect(selectWindowsRelease([{ ...candidate, html_url: root + '/tag/v2.0.0' }], '3.5.0').kind).toBe('unavailable');
    expect(selectWindowsRelease([{ ...candidate, assets: windows('3.0.0').assets }], '3.5.0').kind).toBe('unavailable');
  });
  it('rejects untrusted release/asset links', () => {
    const bad = release(); bad.assets[0]!.browser_download_url = 'https://example.org/update.exe';
    expect(selectWindowsRelease([bad], '1.0.0').kind).toBe('unavailable');
    expect(selectWindowsRelease([{ ...release(), html_url: 'https://github.com.evil.org/releases/tag/v2.0.0' }], '1.0.0').kind).toBe('unavailable');
  });
  it('aborts an unanswered request after five seconds', async () => {
    vi.useFakeTimers();
    try {
      const request = vi.fn((_url: RequestInfo | URL, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new Error('aborted')));
      }));
      const result = checkWindowsUpdate('3.5.0', request, 'stable');
      await vi.advanceTimersByTimeAsync(5000);
      expect(request.mock.calls[0]![1]?.signal?.aborted).toBe(true);
      expect((await result).kind).toBe('failed');
    } finally {
      vi.useRealTimers();
    }
  });
  it('uses a bounded, cookie-free request and never reports a transport failure as current', async () => {
    const request = vi.fn().mockResolvedValue(new Response(JSON.stringify([release('v1.1.0')]), { status: 200 }));
    expect((await checkWindowsUpdate('1.0.0', request)).kind).toBe('available');
    expect(request).toHaveBeenCalledWith(RELEASE_API, expect.objectContaining({ credentials: 'omit', cache: 'no-store', referrerPolicy: 'no-referrer' }));
    expect((await checkWindowsUpdate('1.0.0', vi.fn().mockRejectedValue(new Error('offline')))).kind).toBe('failed');
    expect(await checkWindowsUpdate('1.0.0', vi.fn().mockResolvedValue(new Response('', { status: 403, headers: { 'x-ratelimit-remaining': '0' } })))).toMatchObject({ kind: 'failed', reason: expect.stringContaining('rate limit') });
  });
});
