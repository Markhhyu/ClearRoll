// @vitest-environment jsdom
// Copy to the mounted desktop's src/controls/w19.test.tsx.
import React, {act} from 'react';
import {createRoot} from 'react-dom/client';
import {afterEach,expect,it,vi} from 'vitest';
vi.mock('../state/session',()=>({beginGesture:vi.fn()}));
import {ScrubSlider} from './controls';

afterEach(()=>vi.unstubAllGlobals());

for (const path of ['up','loss','cancel','blur','merged','disabled','other button']) {
  it('tracks first terminal event: '+path,async()=>{
    vi.stubGlobal('React',React);
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true);
    const div=document.createElement('div');
    document.body.append(div);
    const root=createRoot(div);
    const raf=new Map<number,FrameRequestCallback>();
    let token=0, reset=()=>{};
    vi.stubGlobal('requestAnimationFrame',(f: FrameRequestCallback)=>{raf.set(++token,f);return token});
    vi.stubGlobal('cancelAnimationFrame',(n:number)=>raf.delete(n));
    const calls:string[]=[], values:number[]=[];
    const input={begin:(_:unknown,__:unknown,f:()=>void)=>{calls.push('begin');reset=f},
      preview:(v:number)=>values.push(v),
      finish:()=>calls.push('finish'),abandon:(reason:string)=>{calls.push(reason);reset()}};
    vi.stubGlobal('__temporaryGesture',input);
    try {
      await act(async()=>root.render(<ScrubSlider testId="adj-exposure" value={0} range={[-5,5]}
        disabled={path==='disabled'} label="Exposure" onChange={()=>{}} onPreview={()=>true}/>));
      const el=div.querySelector('.scrub') as HTMLDivElement;
      el.setPointerCapture=vi.fn();
      el.hasPointerCapture=()=>false;
      el.getBoundingClientRect=()=>new DOMRect(0,0,100,20);
      const event=async(type:string,x:number)=>act(async()=>{
        el.dispatchEvent(new PointerEvent(type,{bubbles:true,button:path==='other button'?2:0,
          buttons:type==='pointerup'?0:1,pointerId:1,clientX:x}));
      });
      await event('pointerdown',20);
      for(let n=2;n<=25;n++) {
        if (n===10) {
          if(path==='loss') await event('lostpointercapture',28);
          if(path==='cancel') await event('pointercancel',28);
          if(path==='blur') window.dispatchEvent(new Event('blur'));
        }
        await event('pointermove',19+n);
        if (path!=='merged') await act(async()=>{for(const [i,f] of raf){raf.delete(i);f(n*16)}});
      }
      const prior=calls.slice();
      await event('pointerup',44);
      await event('lostpointercapture',44);
      if (path==='disabled'||path==='other button') {
        expect(calls).toEqual([]);expect(values).toHaveLength(0);
      } else if (path==='cancel') {
        expect(calls).toEqual(['begin','pointercancel']);expect(values).toHaveLength(9);
      } else {
        expect(prior).toEqual(path==='loss'?['begin','finish']:['begin']);
        expect(calls).toEqual(['begin','finish']);
        expect(values).toHaveLength(path==='loss'?9:path==='merged'?2:25);
        expect(values.at(-1)).toBeCloseTo(path==='loss'?-2.2:-.6);
      }
    } finally {
      await act(async()=>root.unmount());div.remove();
    }
  });
}
