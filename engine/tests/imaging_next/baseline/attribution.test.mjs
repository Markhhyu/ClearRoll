import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { patches,transform } from './attribution.mjs';

for (const name of Object.keys(patches)) {
  test('pinned Vite transform '+name,()=>{
    const id='/src/'+name;
    const code=readFileSync(new URL('../../../../desktop'+id,import.meta.url),'utf8');
    assert.match(transform(code,id),/__at/);
    assert.throws(()=>transform(code+' ',id),/drift/);
    assert.equal(transform(code,'unrelated'),undefined);
  });
}
