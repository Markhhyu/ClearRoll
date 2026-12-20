// Apply the path rules of entryOf/decodeCatalog in the JS runtime, per page.
export function compactPage({ paths, nextCursor }) {
  if (!Array.isArray(paths) || (nextCursor !== null && typeof nextCursor !== 'string')) {
    throw new TypeError('invalid path page');
  }
  const seen = new Set();
  const entries = [];
  for (const raw of paths) {
    if (typeof raw !== 'string') throw new TypeError('invalid path');
    const path = raw.trim();
    const id = path.toLowerCase();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    entries.push({ path });
  }
  return { entries, nextCursor };
}
