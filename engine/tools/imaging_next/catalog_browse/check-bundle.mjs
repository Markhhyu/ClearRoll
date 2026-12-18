import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';

const root = resolve(import.meta.dirname,'../../../../desktop/dist/assets');
const scripts = readdirSync(root,{recursive:true}).filter(name=>name.endsWith('.js'));
assert(scripts.length>0,'build ordinary desktop first');
for (const name of scripts) {
  const source = readFileSync(join(root,name),'utf8');
  assert(!source.includes('__crBrowse') && !source.includes('__studyIpc'),name);
}
console.log('Ordinary bundle clear:',scripts.length,'scripts');
