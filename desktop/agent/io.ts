import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { createInterface } from 'node:readline';
import { existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { Refused } from './schema';
export const here=dirname(fileURLToPath(import.meta.url));
const envFirst=(a:string,b:string)=>{const v=process.env[a];return v!==undefined&&v!==''?v:process.env[b];};
const exeBin=process.platform==='win32'?'clearroll.exe':'clearroll';
const legacyAppBin=process.platform==='win32'?'spektralab.exe':'spektralab';
export const appExe=envFirst('CLEARROLL_AGENT_APP','SPEKTRALAB_AGENT_APP')??[join(here,'..',exeBin),join(here,'..',legacyAppBin),
  ...(process.platform==='linux'?[join(process.env.APPDIR??'','usr/bin/clearroll'),'/usr/bin/clearroll',join(process.env.APPDIR??'','usr/bin/spektralab'),'/usr/bin/spektralab']:[])].find(p=>existsSync(p))??join(here,'..',exeBin);
interface Reply<T=unknown> { result:T; payload:Buffer }
interface Header { id?:number; ok?:boolean; result?:unknown; error?:string|{message?:string;code?:string;refused?:boolean;write?:unknown;export?:unknown;registration?:unknown} }
type Waiter={resolve:(v:Reply)=>void;reject:(e:Error)=>void;timer:ReturnType<typeof setTimeout>};
class Child {
  process:ChildProcessWithoutNullStreams; next=1; waiting=new Map<number,Waiter>(); dead=false; deadError?:Error;
  constructor(executable:string,args:string[]){
    this.process=spawn(executable,args,{stdio:['pipe','pipe','pipe'],windowsHide:true});
    this.process.stderr.on('data',b=>process.stderr.write(b));
    this.process.stdin.on('error',e=>this.fail(e));
    this.process.on('error',e=>this.fail(e));this.process.on('exit',()=>this.fail(new Error('ClearRoll service exited. Reconnect the MCP session or restart the CLI to continue.')));
  }
  fail(e:Error){this.dead=true;if(!this.deadError)this.deadError=e;if(!(e as Error & {code?:string}).code)(e as Error & {code?:string}).code='transport';for(const w of this.waiting.values()){clearTimeout(w.timer);w.reject(e)}this.waiting.clear()}
  receive(q:Header,payload=Buffer.alloc(0)) {const w=this.waiting.get(q.id??-1);if(!w)return;this.waiting.delete(q.id??-1);clearTimeout(w.timer);if(q.ok===false){const object=typeof q.error==='object'&&q.error?q.error:null;w.reject(Object.assign(new Error(typeof q.error==='string'?q.error:object?.message??'Service failed'),{code:object?.code,details:object}));}else w.resolve({result:q.result,payload});}
  send(method:string,params:Record<string,unknown>,binary:boolean,timeout=300000,payload?:Buffer):Promise<Reply>{
    if(this.dead){return Promise.reject(Object.assign(new Error(this.deadError?.message??'ClearRoll service exited. Reconnect the MCP session or restart the CLI to continue.'),{code:'transport'}));}
    const id=this.next++,json=Buffer.from(JSON.stringify({id,method,params}));
    return new Promise((resolve,reject)=>{const timer=setTimeout(()=>{this.waiting.delete(id);this.process.kill();reject(Object.assign(new Error(`Timed out: ${method}`),{code:'transport'}))},timeout);this.waiting.set(id,{resolve,reject,timer});
      if(binary){const prefix=Buffer.alloc(8);prefix.writeUInt32LE(json.length,0);prefix.writeUInt32LE(payload?.length??0,4);this.process.stdin.write(Buffer.concat([prefix,json,payload??Buffer.alloc(0)]));}else this.process.stdin.write(json.toString()+'\n');});
  }
  stop(){if(this.dead){try{this.process.kill()}catch{/* already exited */}return;}try{this.process.stdin.end()}catch{/* already closed */}setTimeout(()=>{try{this.process.kill()}catch{/* already exited */}},2000).unref()}
}
export class FileService extends Child {
  constructor(){super(appExe,['--agent-files']);createInterface({input:this.process.stdout}).on('line',line=>{try{this.receive(JSON.parse(line))}catch{this.fail(new Error('Invalid file-service response'))}})}
  async call<T=unknown>(method:string,params:Record<string,unknown>={}):Promise<T> {try{return(await this.send(method,params,false)).result as T}catch(e){const error=e as Error & {code?:string;details?:Record<string,unknown>};if(error.code==='transport'||error.code==='unknown'){const message=error.message.includes('Reconnect')?error.message:error.message+'. Reconnect the MCP session or restart the CLI to continue.';throw Object.assign(new Error(message),{code:'unknown'});}const refused=new Refused(error.message);Object.assign(refused,{code:error.code,details:error.details});throw refused;}}
}
export class NativeHost extends Child {
  private buffered=Buffer.alloc(0);
  constructor(){
    const dir=envFirst('CLEARROLL_HOST_DIR','SPEKTRALAB_HOST_DIR')??dirname(appExe);
    const hostBin=process.platform==='win32'?'clearroll-host.exe':'clearroll-host';
    const legacyHostBin=process.platform==='win32'?'spektralab-host.exe':'spektralab-host';
    const executable=envFirst('CLEARROLL_AGENT_HOST','SPEKTRALAB_AGENT_HOST')??[join(dir,hostBin),join(dir,legacyHostBin)].find(p=>existsSync(p))??join(dir,hostBin);
    const resources=envFirst('CLEARROLL_AGENT_RESOURCES','SPEKTRALAB_AGENT_RESOURCES')??[join(dir,'engine'),join(dir,'host','engine'),join(here,'..','host','engine')].find(p=>existsSync(p));
    if(!resources)throw new Error('Engine resources are missing. Reinstall the complete application.');
    super(executable,['--resources',resources]);
    this.process.stdout.on('data',(b:Buffer)=>{
      this.buffered=Buffer.concat([this.buffered,b]);
      while(this.buffered.length>=8){const h=this.buffered.readUInt32LE(0),p=this.buffered.readUInt32LE(4);
        if(h>8*1024*1024||p>128*1024*1024){this.fail(new Error('Oversized engine response'));this.process.kill();return}
        if(this.buffered.length<8+h+p)return;
        try{this.receive(JSON.parse(this.buffered.subarray(8,8+h).toString()),this.buffered.subarray(8+h,8+h+p))}catch(e){this.fail(e as Error)}
        this.buffered=this.buffered.subarray(8+h+p);
      }
    });
  }
  request=(method:string,params:Record<string,unknown>={},opts?:{timeoutMs?:number;payload?:Buffer})=>this.send(method,params,true,opts?.timeoutMs??300000,opts?.payload);
  async result<T=Record<string,unknown>>(method:string,params:Record<string,unknown>={}):Promise<T>{return(await this.request(method,params)).result as T}
}
export function absolute(path:string){return resolve(path.startsWith('~/')?join(process.env.USERPROFILE??process.env.HOME??'',path.slice(2)):path)}
