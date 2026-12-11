import type { CatalogEntry, Rating } from './catalog';

export type XmpMetadata = Pick<CatalogEntry, 'title' | 'caption' | 'keywords' | 'rating'>;
export const MAX_XMP_BYTES = 1024 * 1024;

const RDF = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#';
const DC = 'http://purl.org/dc/elements/1.1/';
const XMP = 'http://ns.adobe.com/xap/1.0/';
const XML = 'http://www.w3.org/XML/1998/namespace';

/** The Library round-trips its fields through the Adobe XMP Basic and Dublin Core schemas. */
export function encodeXmp(metadata: XmpMetadata): string {
  const escape = (value: string) => value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('\r', '&#13;');
  const langAlt = (name: string, value: string) =>
    `<dc:${name}><rdf:Alt><rdf:li xml:lang="x-default">${escape(value)}</rdf:li></rdf:Alt></dc:${name}>`;
  return [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">',
    `  <rdf:RDF xmlns:rdf="${RDF}">`,
    `    <rdf:Description rdf:about="" xmlns:dc="${DC}" xmlns:xmp="${XMP}" xmp:Rating="${metadata.rating}">`,
    `      ${langAlt('title', metadata.title)}`,
    `      ${langAlt('description', metadata.caption)}`,
    `      <dc:subject><rdf:Bag>${metadata.keywords.map((word) => `<rdf:li>${escape(word)}</rdf:li>`).join('')}</rdf:Bag></dc:subject>`,
    '    </rdf:Description>',
    '  </rdf:RDF>',
    '</x:xmpmeta>',
    '',
  ].join('\n');
}

function child(parent: Element, namespace: string, name: string): Element | undefined {
  return Array.from(parent.children).find((element) => element.namespaceURI === namespace && element.localName === name);
}

function items(element: Element, kind: 'Alt' | 'Bag'): Element[] {
  const container = child(element, RDF, kind);
  return Array.from(container?.children ?? []).filter((item) => item.namespaceURI === RDF && item.localName === 'li');
}

function languageDefault(element: Element, name: 'title' | 'description') {
  const property = child(element, DC, name);
  if (!property) return element.getAttributeNS(DC, name) ?? undefined;
  const alternatives = items(property, 'Alt');
  const value = alternatives.find((item) => item.getAttributeNS(XML, 'lang') === 'x-default') ?? alternatives[0] ?? property;
  return value.textContent ?? '';
}

export function decodeXmp(text: string): Partial<XmpMetadata> {
  if (new TextEncoder().encode(text).byteLength > MAX_XMP_BYTES || /<!DOCTYPE/i.test(text)) {
    throw new Error('Invalid or oversized XMP');
  }
  const doc = new DOMParser().parseFromString(text, 'application/xml');
  const root = doc.getElementsByTagNameNS(RDF, 'RDF')[0];
  if (doc.getElementsByTagName('parsererror').length || !root) throw new Error('Invalid XMP document');
  const result: Partial<XmpMetadata> = {};
  for (const description of Array.from(root.children)) {
    if (description.namespaceURI !== RDF || description.localName !== 'Description') continue;
    const title = languageDefault(description, 'title');
    const caption = languageDefault(description, 'description');
    const subject = child(description, DC, 'subject');
    const rating = (description.getAttributeNS(XMP, 'Rating') ?? child(description, XMP, 'Rating')?.textContent)?.trim();
    if (title !== undefined) result.title = title;
    if (caption !== undefined) result.caption = caption;
    if (subject) result.keywords = [...new Set(items(subject, 'Bag').map((item) => item.textContent?.trim() ?? '').filter(Boolean))];
    if (rating && /^[0-5]$/.test(rating)) result.rating = Number(rating) as Rating;
  }
  return result;
}
