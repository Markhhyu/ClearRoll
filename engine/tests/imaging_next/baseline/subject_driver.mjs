// Local Win64 test driver. Own the dev server before starting Tauri.
import { createRequire } from 'node:module';
import { spawn } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync, copyFileSync } from 'node:fs';
import { join, resolve, dirname } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createInterface } from 'node:readline';
import { basename } from 'node:path';
import { transform as attribution } from './attribution.mjs';

const root = process.cwd();
const desktop = resolve(import.meta.dirname, '../../../../desktop');
const require = createRequire(join(desktop, 'package.json'));
const { createServer } = await import(pathToFileURL(require.resolve('vite')));
const { exe, source, cold, stroke, synthetic, paired, labels, gpu, overlap } = JSON.parse(readFileSync('config.json'));
const input=createInterface({input:process.stdin})[Symbol.asyncIterator]();
await input.next();
// The historical transform only understands the original blocking sources.
// The deployed lane is imported by the page, never transformed by this driver.
const productionThumb=overlap?.wire?.thumb === 'desktop';
const thumb=overlap?.wire?.thumb === true ? await import('./thumb_overlay.mjs') : null;
const token=basename(process.env.CLEARROLL_TEST_DATA_DIR);
const client=readFileSync(join(import.meta.dirname,'subject_page.mjs'),'utf8');
let app, finish;
const complete=new Promise(resolve=>{finish=resolve});
const origin='http://127.0.0.1:5173';
async function route(req,res,next){
  if(req.headers.host!=='127.0.0.1:5173') { res.writeHead(403).end(); return; }
  if(!req.url.startsWith('/__probe/')) return next();
  const key=req.url.slice(9);
  res.setHeader('Cache-Control','no-store');
  if(synthetic && overlap?.wire?.controls && key==='controls.js' && req.method==='GET'){
    res.setHeader('Content-Type','text/javascript');
    res.end(readFileSync(join(import.meta.dirname,'wire_controls.mjs'),'utf8'));
    return;
  }
  if(overlap && key==='overlap.js' && req.method==='GET'){
    res.setHeader('Content-Type','text/javascript');
    res.end(readFileSync(join(import.meta.dirname,'overlap_page.mjs'),'utf8'));
    return;
  }
  if(gpu && key==='route.js' && req.method==='GET'){
    res.setHeader('Content-Type','text/javascript');
    res.end(readFileSync(join(import.meta.dirname,'subject_route.mjs'),'utf8'));
    return;
  }
  if(key==='probe.js' && req.method==='GET'){
    res.setHeader('Content-Type','text/javascript');
    res.end(client);
    return;
  }
  if(req.method!=='POST'||req.headers.origin!==origin||req.headers['x-probe']!==token){
    res.writeHead(403).end();return;
  }
  const chunks=[];
  let size=0;
  for await(const part of req){
    size+=part.length;
    if(size>128*1024*1024) throw new Error('oversize');
    chunks.push(part);
  }
  const buffer=Buffer.concat(chunks);
  if(key==='setup'){
    res.end(JSON.stringify({root,source,cold,stroke,synthetic,paired,gpu,overlap}));return;
  }
  if(key==='done'||key==='failure'){
    if(key==='failure') writeFileSync('failure.json',buffer,{flag:'wx'});
    res.end();finish(key);return;
  }
  if(['environment.json','position.json','last.json'].includes(key)||
      labels.some(label=>['.rgba','.mask','.json'].some(ext=>label+ext===key))){
    writeFileSync(key,buffer);res.end();return;
  }
  const data=JSON.parse(buffer);
  if(key==='paint'){
    writeFileSync('paint.json',JSON.stringify({...data,pid:app.pid}));
    process.stdout.write('paint\n');
    await input.next();
  }else{
    const label=data.label;
    if(!labels.includes(label)) throw new Error('label');
    if(key==='prepare') mkdirSync(label);
    else if(key==='export' && dirname(resolve(data.path))===join(root,label))
      copyFileSync(data.path,label+'.tif');
    else if(key==='check'){
      process.stdout.write(label+'\n');
      await input.next();
    }else throw new Error('operation');
  }
  res.end();
}

const server=await createServer({root:desktop,logLevel:'silent',cacheDir:join(root,'vite'),
  server:{host:'127.0.0.1',port:5173,strictPort:true,hmr:false,cors:false},
  plugins:[{name:'isolated-settings',enforce:'pre',transform(code,id){
    if (thumb) {
      const result=thumb.transform(code,id);
      if(result!==undefined) return result;
    }
    if (!thumb && !productionThumb && overlap?.wire && !overlap.wire.pipe && id.endsWith('/src/host/tauriTransport.ts')) {
      const anchor="await invoke<ArrayBuffer>('host_request', { method, params, timeoutMs: opts.timeoutMs })";
      if(code.split(anchor).length!==2) throw new Error('transport drift');
      const source=readFileSync(join(import.meta.dirname,'mask_wire.mjs'),'utf8');
      const restart="restart: () => invoke('host_restart')";
      const state="(e) => cb(e.payload));\n      stateSubscription";
      if(code.split(restart).length!==2 || code.split(state).length!==2) throw new Error('lifecycle drift');
      code=code.replace(restart,"restart: () => {window.__wire.clear(); return invoke('host_restart')}")
        .replace(state,"(e) => {if(e.payload.phase!=='ready') window.__wire.clear(); cb(e.payload)});\n      stateSubscription");
      return code.replace(anchor,'await wireRequest({ method, params, timeoutMs: opts.timeoutMs })')
        +'\n'+source+'\nconst wireRequest=installWire(invoke,window);';
    }
    if (overlap?.attribution) {
      const probe=attribution(code,id,overlap.lean);
      if (probe!==undefined) return probe;
    }
    if (!overlap || !id.endsWith('/src/state/telemetry.ts')) return;
    // Retain the existing submit clock read, with no extra clock, timer or RPC.
    const anchor='else trace.event.present_ms = performance.now() - trace.received;';
    if (code.split(anchor).length !== 2) throw new Error('telemetry drift');
    return code.replace(anchor, 'else trace.event.present_ms = (trace.event.submitAt = performance.now()) - trace.received;');
  },configureServer(server){
    server.middlewares.use((req,res,next)=>route(req,res,next).catch(()=>{
      // Preserve a loopback failure even when the page cannot POST again.
      // The page's action and assertion site are unknown on this path.
      try {
        writeFileSync('failure.json',JSON.stringify({stage:'driver',sequence:0,arm:0,
          phase:0,step:0,fault:1,category:0,line:0,source:0}),{flag:'wx'});
      } catch { /* Never overwrite a failure already received. */ }
      res.writeHead(500).end();
      finish('failure');
    }));
  },transformIndexHtml:html=>html.replace('<head>',
    '<head><script>localStorage.setItem("ui2.settings",JSON.stringify({checkUpdatesOnStartup:false,aiEpPreference:"cpu"}))</script>'+
    '<script type="module" src="/__probe/probe.js"></script>')} ]});
try {
  await server.listen();
  app=spawn(exe,[],{windowsHide:true,stdio:'ignore'});
  app.on('exit',()=>finish('failure'));
  if(await complete==='done') process.stdout.write('done\n');
  else process.exitCode=1;
} finally {
  app?.kill();
  await server.close();
  process.exit(process.exitCode||0);
}
