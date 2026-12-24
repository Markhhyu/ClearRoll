// Local WebView. Never substitute the presenter, IPC, host or thumbnail code.
import { createRequire } from 'node:module';
import { spawn } from 'node:child_process';
import { readFileSync, writeFileSync } from 'node:fs';
import { join, resolve, basename } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createInterface } from 'node:readline';

const input=createInterface({input:process.stdin})[Symbol.asyncIterator]();
await input.next();
const root=process.cwd(), desktop=resolve(import.meta.dirname,'../../../../desktop');
const require=createRequire(join(desktop,'package.json'));
const { createServer }=await import(pathToFileURL(require.resolve('vite')));
const token=basename(process.env.CLEARROLL_TEST_DATA_DIR);
const config=JSON.parse(readFileSync('config.json','utf8'));
const origin='http://127.0.0.1:5173';
let app, closing=false,finish;
const complete=new Promise(r=>{finish=r});
async function serve(req,res,next) {
  if(req.headers.host!=='127.0.0.1:5173') {res.writeHead(403).end();return}
  if(!req.url.startsWith('/__exercise/')) return next();
  const name=req.url.slice('/__exercise/'.length);
  res.setHeader('Cache-Control','no-store');
  if(name==='page.js' && req.method==='GET') {
    res.setHeader('Content-Type','text/javascript');
    res.end(readFileSync(join(import.meta.dirname,config.nav?'navigation_page.mjs':'exercise_page.mjs'),'utf8'));return;
  }
  if(req.method!=='POST'||req.headers.origin!==origin||req.headers['x-probe']!==token){
    res.writeHead(403).end();return;
  }
  const parts=[];
  let size=0;
  for await(const part of req) {
    size+=part.length;
    if(size>1048576) throw Error('size');
    parts.push(part);
  }
  if(name==='setup'){
    const {files,arms,soak,synthetic}=config;
    res.end(JSON.stringify({files,arms,soak,synthetic,root,nav:config.nav,sync:config.sync}));return;
  }
  if(!['pointer','start','point','cycle','end','failure'].includes(name)) throw Error('name');
  writeFileSync('event.json',JSON.stringify({pid:app.pid,data:JSON.parse(Buffer.concat(parts))}));
  process.stdout.write(name+'\n');
  if(name==='failure') {res.end();finish(false);return}
  await input.next();
  if(name==='end') closing=true;
  res.end();
}

const server=await createServer({root:desktop,logLevel:'silent',cacheDir:join(root,'vite'),
  server:{host:'127.0.0.1',port:5173,strictPort:true,hmr:false,cors:false},
  plugins:[{name:'isolated-exercise',enforce:'pre',transform(code,id) {
    if (config.nav||!id.endsWith('/src/state/telemetry.ts')) return;
    const stamp='else trace.event.present_ms = performance.now() - trace.received;';
    if (code.split(stamp).length!==2) throw Error('telemetry drift');
    return code.replace(stamp,'else { trace.event.present_ms = (trace.event.submitAt = performance.now()) - trace.received; window.__drawWitness?.(frame); }');
  },configureServer(server) {
    server.middlewares.use((req,res,next)=>serve(req,res,next).catch(()=>{res.writeHead(500).end();finish(false)}));
  },transformIndexHtml:html=>html.replace('<head>',
    '<head><script>localStorage.setItem("ui2.settings",JSON.stringify({checkUpdatesOnStartup:false,aiEpPreference:"cpu"}))</script>'+
    '<script type="module" src="/__exercise/page.js"></script>')} ]});
try {
  await server.listen();
  app=spawn(config.exe,[],{windowsHide:true,stdio:'ignore'});
  app.on('exit',code=>finish(closing && code===0));
  app.on('error',()=>finish(false));
  if(await complete) process.stdout.write('done\n');
  else process.exitCode=1;
} finally {
  if (app?.exitCode===null) app.kill();
  await server.close();
  process.exit(process.exitCode||0);
}
