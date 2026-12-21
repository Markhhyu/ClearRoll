// Copy alongside the overlay modules into the disposable desktop folder.
// Run vitest --config thumb_vitest.mjs run src/state/session-preview.test.ts
// This configuration is never imported by the capture driver.
import { resolve } from 'node:path';
import { transform } from './thumb_overlay.mjs';

export default {
  resolve:{alias:{'@shared':resolve('src/shared')}},
  plugins:[{name:'thumb-synthetic',enforce:'pre',transform(code,id) {
    if (!id.endsWith('/src/state/session-preview.test.ts')) return transform(code,id);
    return code.slice(0,code.indexOf("describe('processed preview"))
      .replace('makeThumbFromPrint: async () => null', 'makeThumbFromPrint: img => fake.encode(img)') + '\n(' +
      exercise.toString() + ')(it,vi,expect,fake,frame,()=>session);';
  }}]
};

function exercise(it,vi,expect,fake,frame,getSession) {
  for (const b of [false,true]) for (const delay of ['host','encode']) {
    it('550ms '+delay+'; detached '+b,async()=>{
      const session=getSession(), lane=window.__thumb, live=[];
      const revoke=vi.spyOn(URL,'revokeObjectURL').mockImplementation(()=>{});
      const wait=()=>new Promise(resolve=>setTimeout(resolve,550));
      let seq=0;
      session.sessionStore.setState({nativeSize:{width:7028,height:4688},canvasPx:{width:1600,height:1000}});
      fake.renderView.mockImplementation(async (_,tier,q)=>{
        if(tier==='live') live.push(Date.now());
        if(q.long_edge===320 && ++seq===1 && delay==='host') await wait();
        return {...frame(200),tier};
      });
      fake.encode=async()=>{
        if(seq===1 && delay==='encode') await wait();
        return 'blob:'+seq;
      };
      lane.begin(b);
      const start=Date.now();
      session.setAdjustments(a=>({...a,exposure:-1}));
      await vi.advanceTimersByTimeAsync(399);
      expect(seq).toBe(0);
      await vi.advanceTimersByTimeAsync(1);
      expect(seq).toBe(1);
      await vi.advanceTimersByTimeAsync(10);
      session.setAdjustments(a=>({...a,exposure:2}));
      await vi.advanceTimersByTimeAsync(540);
      expect(live.map(t=>t-start)).toEqual([0,b?410:950]);
      await vi.advanceTimersByTimeAsync(401);
      expect(lane.read().fresh).toBe(true);
      expect(lane.read().stats.errors).toBe(0);
      if(delay==='encode') expect(revoke).toHaveBeenCalledWith('blob:1');
      revoke.mockRestore();
    });
  }
  it('five rapid edits, undo and redo with an outstanding encode', async()=>{
    const session=getSession(), lane=window.__thumb;
    session.sessionStore.setState({nativeSize:{width:7028,height:4688},canvasPx:{width:1600,height:1000}});
    fake.renderView.mockImplementation(async (_,tier,q)=>({...frame(200),tier,ev:q.adjustments.exposure}));
    let first=true;
    fake.encode=async img=>{
      if(first){first=false;await new Promise(resolve=>setTimeout(resolve,550));}
      return 'blob:'+img.ev;
    };
    lane.begin(true);
    session.setAdjustments(a=>({...a,exposure:-1}));
    await vi.advanceTimersByTimeAsync(410);
    for(let n=2;n<=6;n++){
      session.setAdjustments(a=>({...a,exposure:n/2}));
      await vi.advanceTimersByTimeAsync(30);
    }
    session.undo();
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.renderView.mock.calls.filter(c=>c[1]==='live')).toHaveLength(7);
    await vi.advanceTimersByTimeAsync(450);
    expect(lane.read().url).toBe('blob:'+session.sessionStore.getState().sidecar.adjustments.exposure);
    // history.ts takes the pre-edit snapshot at t=500, before the n=5 step.
    expect(session.sessionStore.getState().sidecar.adjustments.exposure).toBe(2);
    session.redo();
    await vi.advanceTimersByTimeAsync(450);
    expect(lane.read().url).toBe('blob:3');
    expect(lane.read().stats.peak).toBe(1);
  });
}
