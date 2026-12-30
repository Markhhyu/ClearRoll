// Inserted only into an isolated copy of live-verify.mjs. No product changes.
await record('A610 film scheduling and navigation', 'perf', async () => {
  const study={drags:[], switches:[]};
  const fail=(why,data)=>{throw new Error(why+' '+JSON.stringify(data));};
  const persist=name=>writeFileSync(join(outDir,name+'.json'),JSON.stringify(study,null,2));
  const settle=async(version=-1)=>{
    await page.waitForFunction(v=>{
      const s=globalThis.__CLEARROLL_TEST__.getState();
      return s.lastError || (s.imageVersion>v && s.badge==='full' && s.print?.tier==='full' &&
        !s.developing && !s.redecoding && !s.batchExporting && !!s.engineSession);
    },version,{timeout:opts.timeoutMs});
    const error=await page.evaluate(()=>globalThis.__CLEARROLL_TEST__.getState().lastError);
    if(error) fail('settle',error);
  };
  const snapshot=()=>page.evaluate(async()=>{
    const api=globalThis.__CLEARROLL_TEST__;
    // getTelemetry itself can send memory_report. Only read counters at boundaries.
    const t=(await api.getTelemetry()).telemetry, s=api.getState();
    const p=api.getFullSidecar().params, a=api.linearViewportState();
    return {time:performance.now(), version:s.imageVersion, render:t.renderCount, stale:t.staleDrops,
      draw:t.canvasDrawCount, requests:a.renderRequests, exposure:p.exposureBaselineEV,
      compensation:p.exposureCompensationEV, tier:s.print?.tier, badge:s.badge,
      last:t.recentRenders.at(-1), errors:t.errorCount};
  });
  await page.evaluate(()=>{
    const api=globalThis.__CLEARROLL_TEST__;
    if(api.getState().hello?.api!=='vulkan'||api.getState().frameKind!=='raw')
      throw new Error('expected native RAW');
    api.showModule('develop');
    api.zoomToFit();
    api.setParams({filmStock:'kodak_vision3_50d',printStock:'kodak_2383',autoExposure:false,
      exposureBaselineEV:.25,exposureCompensationEV:0,grainActive:false,glareActive:false,halationActive:false});
  });
  await page.locator('#darkroom-preDev').click({timeout:5000});
  const slider=page.getByTestId('film-exposure').locator('[role="slider"]');
  await waitForIdleRender(page,opts.timeoutMs);
  await settle();
  for(const [block,order] of ['PDS','DSP','SPD'].entries()){
    const target=[-.3125,.375,-.4375][block];
    const values=Array.from({length:90},(_,i)=>i===89?target:+(.78*Math.sin((i+1)*Math.PI/45)).toFixed(4));
    for(const mode of order){
      const reset=await page.evaluate(()=>{
        const a=globalThis.__CLEARROLL_TEST__,v=a.getState().imageVersion;
        if(a.getFullSidecar().params.exposureBaselineEV===0) return -1;
        a.setParams({exposureBaselineEV:0});
        return v;
      });
      await settle(reset);
      await slider.scrollIntoViewIfNeeded({timeout:5000});
      await slider.hover({timeout:5000});
      const before=await snapshot();
      if(before.exposure!==0||before.compensation!==0) fail('reset',before);
      const box=await slider.evaluate((s,{mode,values,before})=>{
        const api=globalThis.__CLEARROLL_TEST__,sid=api.getState().engineSession;
        const r=s.getBoundingClientRect();
        const lo=Number(s.getAttribute('aria-valuemin')),hi=Number(s.getAttribute('aria-valuemax'));
        if(r.width<40||!(lo<-.78&&hi>.78)||!s.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))
          throw new Error('lost slider');
        const w=window.motionStudy={arrivals:[],versions:[],submitted:[]};
        const now=()=>performance.now();
        let prev=before.version, pending=-1, sent=-1, lastValue=0;
        const sample=()=>{
          const st=api.getState();
          if(st.engineSession!==sid||st.lastError) w.error=st.lastError||'lost session';
          if(st.imageVersion!==prev){
            prev=st.imageVersion;
            w.versions.push({at:now(),version:prev,tier:st.print?.tier,badge:st.badge});
          }
          return prev;
        };
        function submit(i){
          const v=sample();
          if(values[i]===lastValue) return;
          lastValue=values[i]; sent=v;
          if(i===values.length-1) w.finalFloor=v;
          w.submitted.push({index:i,at:now(),version:v});
          api.setParams({exposureBaselineEV:lastValue});
        }
        function tick(){
          const v=sample();
          if(mode==='S'&&pending>=0&&v>sent){
            const i=pending; pending=-1;
            submit(i);
          }
          if(!w.stop) w.timer=requestAnimationFrame(tick);
        }
        function release(){
          w.release=now();
          w.version=sample();
          if(mode==='P') w.finalFloor=w.version;
          w.requests=api.linearViewportState().renderRequests;
          w.stale=api.linearViewportState().staleDrops;
        }
        if(mode==='P'){
          const listener=e=>{
            if(e.type==='pointerdown') w.start=now();
            if(e.type==='pointermove'&&(e.buttons&1)) w.arrivals.push(now());
            if(e.type==='pointerup'){
              release();
              for(const k of ['pointerdown','pointermove','pointerup']) s.removeEventListener(k,listener);
            }
          };
          for(const k of ['pointerdown','pointermove','pointerup']) s.addEventListener(k,listener);
        }else{
          api.beginGesture();
          w.start=now();
          values.forEach((_,i)=>setTimeout(()=>{
            w.arrivals.push(now());
            if(mode==='S'){pending=i;sample();if(prev>sent){pending=-1;submit(i);}}
            else submit(i);
            if(i===values.length-1) release();
          },1000*(i+1)/60));
        }
        tick();
        return {x:r.x,y:r.y+r.height/2,width:r.width,lo,hi};
      },{mode,values,before});
      if(mode==='P'){
        const x=v=>box.x+box.width*(v-box.lo)/(box.hi-box.lo);
        await page.mouse.move(x(0),box.y);
        await page.mouse.down();
        const t=performance.now();
        try{
          for(const [i,v] of values.entries()){
            const delay=t+1000*(i+1)/60-performance.now();
            if(delay>0) await new Promise(resolve=>setTimeout(resolve,delay));
            await page.mouse.move(x(v),box.y);
          }
        }finally{await page.mouse.up();}
      }
      await page.waitForFunction(()=>!!window.motionStudy.release,null,{timeout:5000});
      const sampledAfterRelease=await snapshot();
      await page.waitForFunction(()=>{
        const w=window.motionStudy;
        // An earlier full may unblock the pending release. It cannot satisfy it.
        return w.error||(w.finalFloor!==undefined&&w.versions.some(v=>
          v.at>=w.release&&v.version>w.finalFloor&&v.badge==='full'&&v.tier==='full'));
      },null,{timeout:opts.timeoutMs});
      const raw=await page.evaluate(()=>{
        const w=window.motionStudy;
        w.stop=true;cancelAnimationFrame(w.timer);return w;
      });
      if(raw.error) fail('sample',raw);
      await settle(before.version);
      await waitForIdleRender(page,opts.timeoutMs);
      const after=await snapshot(), actual=Number(await slider.getAttribute('aria-valuenow'));
      const full=raw.versions.find(v=>v.at>=raw.release&&v.version>raw.finalFloor&&
        v.badge==='full'&&v.tier==='full');
      const last=raw.submitted.at(-1);
      const live=raw.versions.find(v=>v.tier==='live'&&v.at>=raw.release&&v.version>raw.finalFloor);
      const atRelease={requests:raw.requests-before.requests,version:raw.version-before.version,
        stale:raw.stale-before.stale};
      const row={block,mode,target,actual,before,sampledAfterRelease,after,atRelease,
        moves:raw.arrivals.length,span:raw.release-raw.start,
        toLive:live?live.at-raw.release:null,toFull:full.at-raw.release,raw};
      console.log('Motion',JSON.stringify({block,mode,atRelease,moves:row.moves,actual,
        submitted:raw.submitted.length,toLive:row.toLive,toFull:row.toFull}));
      if(!Number.isFinite(actual)||Math.abs(after.exposure-actual)>.005||after.compensation!==0||
        Math.abs(target-actual)>(mode==='P'?1.5*(box.hi-box.lo)/box.width+.01:.005)||
        !raw.start||row.moves<2||row.span<=0||after.draw<=before.draw||after.errors!==before.errors||
        after.last?.tier!=='full'||after.last.status!=='presented'||after.version!==full.version||
        (mode!=='P'&&(last?.index!==89||raw.arrivals.length!==90||after.exposure!==target)))
        fail('drag',row);
      study.drags.push(row);
      persist('motion-partial');
    }
  }
  // Exercise the production selection path with ordinary filmstrip clicks. A
  // hidden filmstrip is reported separately as bridge selection (no dwell).
  const paths=[...'ABC'].map(k=>join(dirname(photoPath),k+'.dng'));
  await page.evaluate(async paths=>{
    const a=globalThis.__CLEARROLL_TEST__;
    await a.openPaths(paths);
    a.showModule('develop');
    a.zoomToFit();
  },paths);
  const nav=async(index,gen)=>{
    await page.waitForFunction(({index,gen})=>{
      const api=globalThis.__CLEARROLL_TEST__,s=api.getState(),n=api.getNavigationTrace();
      const e=n.entries.find(v=>v.generation===n.active);
      return s.lastError||(!n.pending&&n.active>gen&&n.fullSource&&n.displayed?.generation===n.active&&
        n.displayed.source==='engine'&&e?.index===index&&e.engineDrawMs!==undefined&&
        s.badge==='full'&&!s.developing&&!s.redecoding);
    },{index,gen},{timeout:opts.timeoutMs});
    const result=await page.evaluate(()=>{
      const a=globalThis.__CLEARROLL_TEST__,s=a.getState(),n=a.getNavigationTrace();
      return {path:s.selection,count:s.frameCount,error:s.lastError,version:s.imageVersion,
        entry:n.entries.find(v=>v.generation===n.active),width:s.nativeSize?.width,
        height:s.nativeSize?.height,stats:a.sampleFrameStats(),exposure:a.getFullSidecar().params.exposureBaselineEV};
    });
    const path=result.path;
    delete result.path;
    if(!path||resolve(path).toLowerCase()!==resolve(paths[index]).toLowerCase()||result.error||
       result.count!==3||!result.stats?.nonZeroPixels||result.width!==[6000,7200,8256][index]||
       result.height!==[4000,4800,5504][index]) fail('navigation mismatch',result);
    return result;
  };
  const initial=await nav(0,-1);
  let gen=initial.entry.generation;
  const thumbs=page.getByTestId('filmstrip').locator('.thumb');
  const kind=(await thumbs.count())===3&&await thumbs.first().isVisible()?'filmstrip':'bridge';
  for(const index of [1,2,0]){
    if(kind==='filmstrip') await thumbs.nth(index).click({timeout:5000});
    else await page.evaluate(path=>globalThis.__CLEARROLL_TEST__.selectFrame(path),paths[index]);
    const result=await nav(index,gen);
    gen=result.entry.generation;
    console.log('Navigation',kind,JSON.stringify(result.entry));
    study.switches.push({index,kind,...result});
    persist('motion-partial');
  }
  if(Math.abs(initial.exposure-study.switches.at(-1).exposure)>.00001)
    fail('A changed on return',study.switches.at(-1));
  persist('motion');
  return {drags:study.drags.length,switches:study.switches.length,kind};
});
