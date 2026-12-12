import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { build } from 'vite';

// Bundle just the production drawing code, without the app, Tauri or a server.
const [result] = await build({
  configFile: false,
  resolve: { alias: { '@shared': join(import.meta.dirname, '../../src/shared') } },
  build: {
    write: false,
    lib: { entry: join(import.meta.dirname, 'chart.mjs'), formats: ['iife'], name: 'ClearRollChart' },
  },
});
const script = result.output[0].code;
writeFileSync(process.argv[2], `<!doctype html><meta charset="utf-8">
<style>body{margin:0;display:flex}div{width:64px;height:64px;background:rgb(190,117,72)}
body>*{flex:none}
body:after{content:"";position:absolute;top:64px;left:0;width:256px;height:64px;
background:linear-gradient(to right,black 25%,white 25% 50%,black 50% 75%,white 75%)}</style>
<body><div></div><script>${script}</script></body>`);
