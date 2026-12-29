// Real installed app's isolated verification page. Use actual pointer handlers.
await record('Synthetic RAW slider pointer trace', 'perf', async () => {
  await page.evaluate(() => {
    const api=globalThis.__CLEARROLL_TEST__;
    api.showModule('develop');
    api.zoomToFit();
    api.setParams({filmStock:'kodak_vision3_50d', printStock:'kodak_2383',
      autoExposure:false,exposureBaselineEV:0,exposureCompensationEV:0,
      grainActive:false,glareActive:false,halationActive:false});
  });
  await waitForIdleRender(page,opts.timeoutMs);
  const cases=[];
  for(const [tab,selector] of [['postDev','adj-exposure'],['preDev','film-exposure']]){
    await page.locator('#darkroom-'+tab).click({timeout:5000});
    const el=page.getByTestId(selector).locator('[role="slider"]');
    await waitForIdleRender(page,opts.timeoutMs);
    await el.scrollIntoViewIfNeeded({timeout:5000});
    await el.hover({timeout:5000});
    const snap=()=>page.evaluate(async()=>{
      const api=globalThis.__CLEARROLL_TEST__,state=api.getState(),t=(await api.getTelemetry()).telemetry;
      return {version:state.imageVersion,render:t.renderCount,draw:t.canvasDrawCount,stale:t.staleDrops,
        grade:state.adjustments.exposure,film:state.params.exposureCompensationEV,baseline:api.getFullSidecar().params.exposureBaselineEV};
    });
    const before=await snap();
    const {box,range}=await el.evaluate(s=>{
      const r=s.getBoundingClientRect();
      if (r.width<40 || !s.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))) {
        throw Error('cannot hit selected slider');
      }
      const events=[];
      window.pointerStudy={events};
      for(const name of ['pointerdown','pointermove','pointerup']) {
        s.addEventListener(name,e=>{
          if(name==='pointermove' && !(e.buttons&1)) return;
          events.push({type:name,t:performance.now(),x:e.clientX});
        });
      }
      return {box:{x:r.x,y:r.y,width:r.width,height:r.height},
              range:['aria-valuemin','aria-valuemax','aria-valuenow'].map(k=>Number(s.getAttribute(k)))};
    });
    const x=ev=>box.x+box.width*(ev-range[0])/(range[1]-range[0]);
    const y=box.y+box.height/2;
    await page.mouse.move(x(0),y);
    await page.mouse.down();
    const start=performance.now();
    try {
      for(let i=1;i<=120;i++){
        const wait=start+1000*i/60-performance.now();
        if(wait>0) await new Promise(resolve=>setTimeout(resolve,wait));
        await page.mouse.move(x(i===120 ? .375 : .78*Math.sin(2*Math.PI*i/120)),y);
      }
    } finally { await page.mouse.up(); }
    const during=await snap();
    const events=await page.evaluate(()=>window.pointerStudy.events);
    await waitForIdleRender(page,opts.timeoutMs);
    const after=await snap();
    const value=Number(await el.getAttribute('aria-valuenow'));
    const moved=events.filter(e=>e.type==='pointermove');
    if(Math.abs((tab==='postDev'?after.grade:after.film+after.baseline)-value)>.005 || events[0]?.type!=='pointerdown'||events.at(-1)?.type!=='pointerup'||moved.length<2||
       after.version<=before.version || after.draw<=before.draw ||
       Math.abs(value-.375)>(range[1]-range[0])*1.5/box.width+.01) {
      throw Error(JSON.stringify({selector,before,during,after,value,count:events.length,range}));
    }
    cases.push({selector,before,during,after,value,moveEvents:moved.length,span:events.at(-1).t-events[0].t});
    console.log('Pointer',JSON.stringify(cases.at(-1)));
  }
  return {cases};
});
