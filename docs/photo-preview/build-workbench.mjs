// Assemble an offline HTML preview without installing a server or loading external assets.
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const file=name=>new URL(name,import.meta.url);
const source=name=>readFileSync(file(name),'utf8').trim().replaceAll('\r\n','\n');
export function workbench() {
  const script=['inspection.js','roll.js','copy-workspace.js','workflow.js','series.js','workbench.js'].map(source).join('\n');
  const hash=createHash('sha256').update(script,'utf8').digest('base64');
  const image=readFileSync(file('sea.jpg')).toString('base64');
  return source('workbench.html')
    .replace("script-src 'self'", "script-src 'sha256-"+hash+"'")
    .replace(/<link rel="stylesheet" href="(workbench|workflow|series|copy-workspace)\.css">/g,(_,name)=>'<style>'+source(name+'.css')+'</style>')
    .replace(/<script defer src="(?:workbench|inspection|roll|workflow|series|copy-workspace)\.js"><\/script>/g,'')
    .replace('src="sea.jpg"','src="data:image/jpeg;base64,'+image+'"')
    .replace('</body>',()=>'<script>'+script+'</script></body>');
}
if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href===import.meta.url) {
  if (process.argv.length!==3) throw Error('Supply one new output HTML path.');
  writeFileSync(process.argv[2],workbench(),{flag:'wx'});
}
