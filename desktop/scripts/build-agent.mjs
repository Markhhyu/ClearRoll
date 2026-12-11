// Build the legacy CLI/MCP reference for compatibility tests.
// node scripts/build-agent.mjs [REFERENCE_DIRECTORY]
import { build } from 'esbuild';
import { dirname, resolve, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { mkdirSync, cpSync } from 'node:fs';
const desktop=resolve(dirname(fileURLToPath(import.meta.url)),'..');
const app=resolve(process.argv.slice(2).find(a=>!a.startsWith('--'))??join(desktop,'agent-dist'));
const out=join(app,'agents');mkdirSync(out,{recursive:true});
await build({entryPoints:[join(desktop,'agent/main.ts')],outfile:join(out,'agent.mjs'),bundle:true,platform:'node',format:'esm',target:'node24',
  tsconfig:join(desktop,'tsconfig.base.json'),plugins:[{name:'headless-adapters',setup(b){
    b.onResolve({filter:/^(\.\.\/platform|\.\.\/ports\/exportHost)$/},args=>{
      if(!args.importer.replaceAll('\\','/').includes('/src/export/'))return;
      return{path:join(desktop,'agent',args.path.endsWith('exportHost')?'host.ts':'platform.ts')};
    });
  }}]});
// Use the tracked catalogue so the reference works without a web build.
cpSync(resolve(desktop,'../modern_UI/Spektrafilm/Spektrafilm/Resources/StockCatalog.json'),join(out,'StockCatalog.json'));
console.log(`Agent reference staged at ${out}`);
