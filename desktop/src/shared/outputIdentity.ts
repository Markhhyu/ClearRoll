// Lexical aliases only. The host's atomic no-replace is still authoritative.
export function pathKey(path: string) {
  const windows = /^(?:[a-z]:|[\\/]{2})/i.test(path);
  const name = windows
    ? path.replace(/\\/g, '/').toLowerCase().replace(/^\/\/\?\/unc\//, '//').replace(/^\/\/\?\//, '')
    : path;
  const root = name.match(/^(?:[a-z]:\/|\/\/|\/)/i)?.[0] ?? '';
  const parts: string[] = [];
  for (const part of name.slice(root.length).split('/')) {
    if (!part || part === '.') continue;
    if (part === '..') {
      if (parts.length > (root === '//' ? 2 : 0) && parts.at(-1) !== '..') parts.pop();
      else if (!root) parts.push(part);
    } else {
      parts.push(windows ? part.replace(/[. ]+$/, '') : part);
    }
  }
  return root + parts.join('/');
}

export type ContentStatus = 'matched' | 'changed' | 'unknown';
export type OutputRef = { path: string; exportedAt: number; contentSha256?: string };

export function hasDigest(value: unknown): value is string {
  return typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
}

/** Reference identity only. The native verifier checks the actual bytes. */
export function sameReceipt(a: OutputRef, b: OutputRef | undefined) {
  return !!b && a.path === b.path && a.exportedAt === b.exportedAt && a.contentSha256 === b.contentSha256;
}

export function fileRef({ path, exportedAt, contentSha256 }: OutputRef): OutputRef {
  return { path, exportedAt, ...(contentSha256 && { contentSha256 }) };
}
