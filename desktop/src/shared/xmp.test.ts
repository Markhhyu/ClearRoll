// @vitest-environment jsdom
import { expect, it } from 'vitest';
import { decodeXmp, encodeXmp } from './xmp';

it('round-trips editable catalogue metadata with XML metacharacters and Unicode', () => {
  const metadata = { title: '人像 & 光 <2>', caption: 'A "quote"\nNext line', keywords: ['甲', 'A & B'], rating: 4 as const };
  expect(decodeXmp(encodeXmp(metadata))).toEqual(metadata);
});

it('reads standard RDF namespace aliases, attributes and the default language', () => {
  const data = `<r:RDF xmlns:r="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
    xmlns:meta="http://ns.adobe.com/xap/1.0/" xmlns:d="http://purl.org/dc/elements/1.1/">
    <r:Description meta:Rating="3"><d:title><r:Alt><r:li xml:lang="fr">Autre</r:li>
    <r:li xml:lang="x-default">Default</r:li></r:Alt></d:title>
    <d:subject><r:Bag><r:li>one</r:li><r:li>one</r:li></r:Bag></d:subject></r:Description>
    </r:RDF>`;
  expect(decodeXmp(data)).toEqual({ title: 'Default', rating: 3, keywords: ['one'] });
});

it('rejects malformed XML and DTDs and leaves unsupported fields absent', () => {
  expect(() => decodeXmp('<invalid')).toThrow();
  expect(() => decodeXmp('<!DOCTYPE foo><foo />')).toThrow();
  expect(decodeXmp('<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"/>')).toEqual({});
});
