import React from 'react';
import {createRoot} from 'react-dom/client';
import {flushSync} from 'react-dom';

const root = createRoot(document.querySelector('main'));
flushSync(() => root.render(<canvas width="960" height="640"/>));
const canvas = document.querySelector('canvas');
const report = data => window.__TAURI__.core.invoke('report', {text: JSON.stringify(data)});
const load = async id => {
  const r = await fetch(window.__TAURI_INTERNALS__.convertFileSrc(String(id), 'spkframe'));
  if (!r.ok) throw Error('frame transfer ' + r.status);
  const pixels = new Uint8Array(await r.arrayBuffer());
  if (pixels.length !== 1920 * 1280 * 4) throw Error('frame size');
  return pixels;
};
const shader = `
@group(0) @binding(0) var src: texture_2d<f32>;
@group(0) @binding(1) var<uniform> n: u32;
@vertex fn vs(@builtin(vertex_index) i: u32) -> @builtin(position) vec4f {
  var p=array<vec2f,3>(vec2f(-1,-1), vec2f(3,-1), vec2f(-1,3));
  return vec4f(p[i],0,1);
}
@fragment fn fs(@builtin(position) p: vec4f) -> @location(0) vec4f {
  let xy=vec2u(p.xy);
  if (n==256u) {return vec4f(textureLoad(src,vec2i(xy*2u),0).rgb,1);}
  if (xy.x<32u && xy.y<32u) { return vec4f(f32(n), f32(255u-n),85,255)/255.; }
  let uv=(2u*xy+n*vec2u(13,7))%vec2u(1920,1280);
  let color=textureLoad(src,vec2i(uv),0).rgb;
  let gain=0.75+f32(n%9u)*0.0625;
  return vec4f(clamp((color-0.5)*gain+0.5,vec3f(0),vec3f(1)),1);
}`;
window.beginFrame = async (first, upload, fenced, paired, shared, stream=false) => {
  window.started=true;
  let error;
  const fail = e => {
    error ??= String(e?.message ?? e);
    return report({error});
  };
  try {
    const adapter = await navigator.gpu.requestAdapter({powerPreference:'high-performance'});
    const d = await adapter.requestDevice();
    d.addEventListener('uncapturederror',e=>fail(e.error));
    d.lost.then(fail);
    const ctx=canvas.getContext('webgpu'), format=navigator.gpu.getPreferredCanvasFormat();
    ctx.configure({device:d,format,alphaMode:'opaque'});
    const module=d.createShaderModule({code:shader});
    const pipeline=await d.createRenderPipelineAsync({layout:'auto',vertex:{module,entryPoint:'vs'},
      fragment:{module,entryPoint:'fs',targets:[{format}]}});
    const uniform=d.createBuffer({size:16,usage:GPUBufferUsage.UNIFORM|GPUBufferUsage.COPY_DST});
    let pixels=stream?new Uint8Array(1920*1280*4):await load(first), bind, tex;
    const info=adapter.info;
    const metadata={vendor:info.vendor,architecture:info.architecture,device:info.device,
      description:info.description,fallback:info.isFallbackAdapter,format,upload,stream,ua:navigator.userAgent};
    if (info.isFallbackAdapter) throw Error('software adapter');
    let released=0, stamps=0;
    let count=0, writes=0, loads=stream?0:1, last=-1;
    window.finish = async () => {
      await d.queue.onSubmittedWorkDone();
      await report({...metadata,count,writes,loads,last,error,paired,shared,stamps,released});
    };
    const draw = view => {
      const enc=d.createCommandEncoder();
      const pass=enc.beginRenderPass({colorAttachments:[{view,
        clearValue:[0,0,0,1],loadOp:'clear',storeOp:'store'}]});
      pass.setPipeline(pipeline);pass.setBindGroup(0,bind);pass.draw(3);pass.end();
      d.queue.submit([enc.finish()]);
    };
    const readback = async n => {
      const target=d.createTexture({size:[960,640],format,
        usage:GPUTextureUsage.RENDER_ATTACHMENT|GPUTextureUsage.COPY_SRC});
      draw(target.createView());
      const buf=d.createBuffer({size:960*640*4,usage:GPUBufferUsage.COPY_DST|GPUBufferUsage.MAP_READ});
      const enc=d.createCommandEncoder();
      enc.copyTextureToBuffer({texture:target},{buffer:buf,bytesPerRow:3840},[960,640]);
      d.queue.submit([enc.finish()]);
      await buf.mapAsync(GPUMapMode.READ);
      const bytes=new Uint8Array(buf.getMappedRange()).slice();
      buf.unmap();buf.destroy();target.destroy();
      if(format==='bgra8unorm') for(let i=0;i<bytes.length;i+=4){
        const tmp=bytes[i];bytes[i]=bytes[i+2];bytes[i+2]=tmp;
      }
      await window.__TAURI__.core.invoke('sample',bytes,{headers:{'x-frame':String(n)}});
    };
    if(shared) window.chrome.webview.addEventListener('sharedbufferreceived', e => {
      window.advance(e.additionalData.n,0,e.getBuffer(),e.additionalData.check);
    });
    window.advance=async(n,id,buffer,check)=>{
      try {
        if(stream && (n!==last+1 || (n>0 && (!buffer || buffer.byteLength!==1920*1280*4)))) throw Error('sequence');
        if (id) { pixels=await load(id); loads++; }
        if (buffer) { pixels=new Uint8Array(buffer); loads++; }
        if (paired && n>0) {
          if (n!==last+1 || shared!==Boolean(buffer) || pixels.length!==1920*1280*4 ||
              pixels[4]!==n || pixels[5]!==255-n || pixels[6]!==85) throw Error('wrong frame');
          stamps++;
        }
        if (!tex || upload) {
          if (!stream || !tex) {
          tex?.destroy();
          tex=d.createTexture({size:[1920,1280],format:'rgba8unorm',
            usage:GPUTextureUsage.COPY_DST|GPUTextureUsage.TEXTURE_BINDING});
          bind=d.createBindGroup({layout:pipeline.getBindGroupLayout(0),
            entries:[{binding:0,resource:tex.createView()},{binding:1,resource:{buffer:uniform}}]});
          }
          d.queue.writeTexture({texture:tex},pixels,{bytesPerRow:1920*4},[1920,1280]);
          if(buffer) {
            window.chrome.webview.releaseBuffer(buffer);
            pixels=null;
            released++;
          }
          writes++;
        }
        d.queue.writeBuffer(uniform,0,new Uint32Array([stream?256:n]));
        draw(ctx.getCurrentTexture().createView());
        count++;
        last=n;
        if (n===0) await report({...metadata,count,writes,loads,last,error,paired,shared,stamps,released});
        if (fenced) {
          await d.queue.onSubmittedWorkDone();
          await window.__TAURI__.core.invoke('done',{n});
          if (stream ? check===1 : [0,1,4,52].includes(n)) await readback(n);
        }
      } catch(e){await fail(e)}
    };
    await window.advance(0,0);
  } catch(e){await fail(e)}
};
