import { describe, expect, it } from 'vitest';
import { MockHost } from './core';

// `sample_linear_print` (HOST-PROTOCOL.md §3) is the Layer 2 eyedropper's only
// host call. The mock answers one fixed cool grey so the desktop's inverse
// maths and the e2e's expected temperature/tint stay reproducible; the wire
// validation mirrors the real host's messages.
const request = (host: MockHost, method: string, params: Record<string, unknown>) =>
  host.handle({ id: 1, method, params });
const result = (r: Awaited<ReturnType<typeof request>>) => r.header.result as Record<string, unknown>;

async function opened() {
  const host = new MockHost({ nativeWidth: 40, nativeHeight: 24 });
  const open = result(await request(host, 'open', { path: '/test/neutral.ARW' }));
  return { host, session: open.session as string, width: open.width as number, height: open.height as number };
}

describe('sample_linear_print mock', () => {
  it('advertises the call and returns the fixed pre-grade sample', async () => {
    const { host, session, width, height } = await opened();
    expect(result(await request(host, 'hello', {})).methods).toContain('sample_linear_print');

    const sample = result(await request(host, 'sample_linear_print', { session, x: 0.5, y: 0.5 }));
    expect(sample).toEqual({ rgb: [0.5, 0.6, 0.7], width, height, radius: 2 });
    // The same sample anywhere: the eyedropper's contract is the colour, not
    // the mock's synthetic landscape.
    expect(result(await request(host, 'sample_linear_print', { session, x: 0.1, y: 0.9, radius: 8 })))
      .toMatchObject({ rgb: [0.5, 0.6, 0.7], radius: 8 });
  });

  it('rejects coordinates outside the source and radii the host cannot read', async () => {
    const { host, session } = await opened();
    for (const params of [{ x: -0.01, y: 0.5 }, { x: 0.5, y: 1.01 }, { x: 'x', y: 0.5 }]) {
      expect((await request(host, 'sample_linear_print', { session, ...params })).header)
        .toMatchObject({ ok: false, error: { code: 'bad_request' } });
    }
    for (const radius of [9, -1, 1.5, '2']) {
      expect((await request(host, 'sample_linear_print', { session, x: 0.5, y: 0.5, radius })).header)
        .toMatchObject({ ok: false, error: { code: 'bad_request' } });
    }
    expect((await request(host, 'sample_linear_print', { session: 'no-such-session', x: 0.5, y: 0.5 })).header)
      .toMatchObject({ ok: false });
  });

  it('binds explicit process_version to the sample and refuses PV1 or unknown versions', async () => {
    const { host, session } = await opened();
    expect(result(await request(host, 'sample_linear_print', { session, x: 0.5, y: 0.5, process_version: 2 })))
      .toMatchObject({ rgb: [0.5, 0.6, 0.7], process_version: 2 });
    expect((await request(host, 'sample_linear_print', { session, x: 0.5, y: 0.5, process_version: 1 })).header)
      .toMatchObject({ ok: false, error: { code: 'unsupported' } });
    expect((await request(host, 'sample_linear_print', { session, x: 0.5, y: 0.5, process_version: 99 })).header)
      .toMatchObject({ ok: false, error: { code: 'bad_request' } });
  });
});
