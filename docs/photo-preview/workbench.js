'use strict';
// P-22 standalone mock. No file handles, product recipes, persistence or network calls.
const $ = id=>document.getElementById(id);
const tr = (zh,en)=>document.documentElement.lang==='en' ? en : zh;
const num = id=>String(id).padStart(2,'0');
const filename = f=>'DSC_00'+num(f.id)+'.ARW';
const pressed = (el,on)=>el.setAttribute('aria-pressed',String(on));
const clamp = (n,lo,hi)=>Math.min(hi,Math.max(lo,n));
const paths = {
  lock:'M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3m-4 4v3',
  wipe:'M3 4h18v16H3zM12 2v20M9 12H5m10 0h4',
  eye:'M2 12q10-15 20 0-10 15-20 0M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  copy:'M7 8h13v13H7zM16 5V3H3v13h2',
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  sliders: 'M3 6h5m4 0h9M3 12h10m4 0h4M3 18h3m4 0h11M8 4h4v4H8zM13 10h4v4h-4zM6 16h4v4H6z',
  undo: 'M8 5l-5 5 5 5M3 10h11q7 0 7 8',
  redo: 'M16 5l5 5-5 5M21 10H10q-7 0-7 8',
  gear: 'M9 2h6l.7 3 2 1 3-.5 2 5-2.5 1.5v2l2 2-3 4-2.5-1-2 1-1 2h-4l-1-2-2-1-2.5 1-3-4 2-2v-2L1.3 10.5l2-5 3 .5 2-1zM16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
  export: 'M12 15V2M7 7l5-5 5 5M4 11v9h16v-9',
  flag: 'M5 22V3m0 1c6-5 8 5 15 0v10c-7 5-9-5-15 0',
  split: 'M12 2v20M9 5H3v14h6M15 5h6v14h-6M17 8v8',
  pair: 'M2 4h8v16H2zM14 4h8v16h-8z',
  gray: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 3v18M15 5v14M18 7v10',
  expand: 'M4 10V4h6M14 4h6v6M20 14v6h-6M10 20H4v-6',
  pin: 'M8 3h8l-1 7 4 4H5l4-4zM12 14v8',
  film: 'M2 4h20v16H2zM7 4v16M17 4v16M2 9h5m-5 6h5M17 9h5m-5 6h5',
  left: 'M15 5l-7 7 7 7', right: 'M9 5l7 7-7 7', close: 'M6 6l12 12M18 6L6 18',

  minus:'M5 12h14', plus:'M5 12h14M12 5v14', reset:'M3 5v6h6M4 10a8.5 8.5 0 1 1 1 7',
};
function icon(key) {
  return '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+paths[key]+'"/></svg>';
}
function translate() {
  for (const n of document.querySelectorAll('[data-en],[data-i]')) {
    if (n.dataset.en) {
      n.dataset.zh ??= n.textContent;
      n.textContent=tr(n.dataset.zh,n.dataset.en);
    }
    if (n.dataset.i && !n.querySelector('svg')) n.insertAdjacentHTML('afterbegin',icon(n.dataset.i));
    if (n.dataset.tip) {
      n.title=n.dataset.tip;
      n.setAttribute('aria-label',n.title);
    }
  }
}
function add(parent,tag,content='',cls='') {
  const el=document.createElement(tag);
  el.textContent=content;
  if (cls) el.className=cls;
  parent.append(el);
  return el;
}
let noticeTimeout;
function announce(message) {
  clearTimeout(noticeTimeout);
  $('notice').textContent=message;
  noticeTimeout=setTimeout(()=>{$('notice').textContent='';},2600);
}

const fields = {
  output:['成片曝光','Exposure',-2,2,.01,0,'EV'],
  contrast:['对比度','Contrast',-100,100,1,0],
  highlights:['高光','Highlights',-100,100,1,0],
  shadows:['阴影','Shadows',-100,100,1,0],
  temp:['色温','Temperature',2500,8500,1,5500,'K','#699afa,#aaaeb4,#f3bf67'],
  tint:['色调','Tint',-100,100,1,0,'','#65bc99,#aaaeb4,#da87ca'],
  saturation:['饱和度','Saturation',-100,100,1,0,'','#929599,#b48969,#e7aa6a'],
  negative:['底片曝光','Negative exposure',-2,2,.01,0,'EV'],
  grain:['颗粒','Grain',0,100,1,0],
  print:['放相亮度','Print brightness',-2,2,.01,0,'EV'],
};
const sections=[
  ['lightness','光线','Light',['output','contrast','highlights','shadows']],
  ['color','色彩','Color',['temp','tint','saturation']],
  ['process','冲印调整','Film and print',['negative','print','grain']],
];
const stocks={
  '50D':['#f5b967',''], '250D':['#b8c591','sepia(.16) contrast(.94) saturate(1.16) '],
  '200T':['#88bede','hue-rotate(12deg) saturate(.75) brightness(1.05) '],
  '500T':['#b7a7d5','hue-rotate(-8deg) contrast(1.17) brightness(.88) '],
};
const papers=[2383,2393];
const initial=Object.fromEntries(Object.entries(fields).map(([key,f])=>[key,f[5]]));
const frames=Array.from({length:9},(_,i)=>({
  id:i+1,panel:Math.floor(i/3),wide:[1,4,8].includes(i+1),crop:[1,1,1.45,1,1,1.4,1,1,1.35][i],
  progress:i===4?'edit':'raw',prior:null,picked:[2,5,7].includes(i+1),pos:camera(),manual:new Set(),
  values:{...initial,stock:'50D',paper:2383,...(i===4 ? {temp:5700,negative:.15,contrast:6} : {})},
}));
const picks=()=>frames.filter(f=>f.picked);
const list=()=>series?.photos ?? pool().filter(f=>matches(f,progressFilter));
const shot=f=>({...f,pos:camera(),source:f});
let current=frames[4], ref=shot(frames[6]), stylePhoto=frames[1];
let library=false,onlyPicks=false,mode='single',proof=null, fine=false;
let gesture=null, focusReturn, focusOwner, libraryScroll=0;
const changedRef=()=>Object.keys(ref.values).some(key=>ref.values[key]!==ref.source.values[key]);

// Illustrative CSS cue, not an emulation. Use the same crop for the stage, strip and histogram.
function look(v) {
  if (!v) return 'none';
  const {negative,temp,tint,print,output,contrast,saturation,highlights,shadows,paper}=v;
  const lift=2**(output/2)*(1+(highlights+shadows)/500);
  const curve=Math.max(.01,(paper===2393 ? 1.14 : 1)+(contrast+highlights/2-shadows/2)/170);
  const warmth=(temp-5500)/3000;
  return stocks[v.stock][1]+'brightness('+2**(negative/2)+') contrast('+(1+negative*.07)+') '+
    'brightness('+2**(print/2)+') contrast('+curve+') brightness('+lift+') saturate('+(1+saturation/100)+') sepia('+
    Math.max(warmth,0)*.55+') hue-rotate('+(warmth*14+tint/4)+'deg)';
}
function crop(f) {
  const w=1/(3.015*f.crop), aspect=f.wide ? 1.5 : 2/3;
  const h=w*2/aspect;
  return {aspect,w,h,x:(f.panel+.5)/3-w/2,y:(1-h)*.42};
}
function photo(parent,f,values=f.values) {
  const el=add(parent,'span','','photo');
  const c=crop(f);
  el.dataset.frame=f.id;
  el.style.setProperty('--aspect',c.aspect);
  el.style.backgroundSize=100/c.w+'% auto';
  el.style.backgroundPosition=100*c.x/(1-c.w)+'% 42%';
  previewLook(el,values);
  return el;
}

function previewLook(el,values) {
  el.style.filter=look(values);
  el.style.setProperty('--grain',(values?.grain||0)*.004);
}

// Sample the adjusted full frame, never the visible zoom crop. File origins may prohibit
// canvas readback. In that case omit the plot. The single-file build embeds the image.
const sample=document.createElement('canvas');
const pixels=sample.getContext('2d',{willReadFrequently:true});
const plot=$('plot').getContext('2d');
let plotBlocked=false, plotFrame, latest;
function histogram(values) {
  latest=values;
  if (plotFrame || plotBlocked || !$('sea').naturalWidth || !$('hist').open) return;
  plotFrame=requestAnimationFrame(()=>{
    plotFrame=0;
    const img=$('sea'), c=crop(current);
    sample.width=current.wide?240:160;
    sample.height=current.wide?160:240;
    pixels.filter=look(latest);
    pixels.drawImage(img,c.x*img.naturalWidth,c.y*img.naturalHeight,c.w*img.naturalWidth,c.h*img.naturalHeight,
      0,0,sample.width,sample.height);
    let data;
    try { data=pixels.getImageData(0,0,sample.width,sample.height).data; }
    catch (e) {
      if (e.name!=='SecurityError') throw e;
      plotBlocked=true;
      $('hist').hidden=true;
      return;
    }
    $('hist').hidden=false;
    const bands=Array.from({length:3},()=>new Uint32Array(128));
    for (let i=0;i<data.length;i+=4) for (let j=0;j<3;j++) bands[j][data[i+j]>>1]++;
    const max=Math.max(...bands.map(band=>Math.max(...band)));
    const {width:w,height:h}=$('plot');
    plot.clearRect(0,0,w,h);
    plot.fillStyle='#ffffff21';
    for(let i=1;i<4;i++) plot.fillRect(i*w/4,0,2,h);
    plot.globalCompositeOperation='screen';
    bands.forEach((band,i)=>{
      plot.beginPath();
      plot.moveTo(0,h);
      for(let x=0;x<128;x++) plot.lineTo(x*w/127,h-2-(h-10)*Math.sqrt(band[x]/max));
      plot.lineTo(w,h);
      plot.fillStyle=['#ff716ca8','#6fdfada8','#729dffa8'][i];
      plot.fill();
    });
    plot.globalCompositeOperation='source-over';
  });
}
$('hist').ontoggle=()=>histogram(current.values);
$('sea').onload=()=>histogram(current.values);
document.documentElement.style.setProperty('--image','url("'+$('sea').src+'")');

function commit(key,value) {
  if (current.values[key]===value) return;
  const after={values:{...current.values,[key]:value},manual:new Set(current.manual).add(key)};
  const changes=[changeFrame(current,after,'edit')];
  keepSeries(changes[0].after.progress);
  record({kind:'edit',frame:current,key,changes});
  applyChanges(changes,'after');
  refresh();
}

const favorites=new Set(['output','temp']);
function layoutControls() {
  for(const [id,,,keys] of sections) {
    const group=$(id);
    group.hidden=keys.every(key=>favorites.has(key));
    for(const key of keys) if (!favorites.has(key)) group.append(rows.get(key));
  }
  for (const key of favorites) $('favorites').append(rows.get(key));
  for (const [key,row] of rows) {
    const pin=row.querySelector('.dock');
    pressed(pin,favorites.has(key));
    pin.title=(favorites.has(key)?tr('取消固定 ','Unpin '):tr('固定 ','Pin '))+fieldName(key);
    pin.setAttribute('aria-label',pin.title);
  }
}
const rows=new Map();
$('tools').addEventListener('click',e=>{
  const group=e.target.closest('summary')?.parentElement;
  if (group && !group.open) requestAnimationFrame(()=>{
    if (group.open) group.scrollIntoView({block:'nearest'});
  });
});
function makeControls() {
  const opened=new Set(Array.from($('groups').querySelectorAll('details[open]'),n=>n.id));
  const first=!rows.size;
  rows.clear();
  $('favorites').replaceChildren();
  $('groups').replaceChildren();
  for (const [id,zh,en,keys] of sections) {
    const group=add($('groups'),'details');
    group.id=id;
    group.open=first ? id!=='process' : opened.has(id);
    const title=add(group,'summary');
    add(title,'span',tr(zh,en));
    add(title,'small');
    groupEye(title,keys,tr(zh,en));
    for (const key of keys) {
      const [cn,eng,min,max,step,base,unit,ramp]=fields[key];
      const name=tr(cn,eng)+(unit?' · '+unit:'');
      const row=add(group,'div','','param');
      rows.set(key,row);
      row.dataset.key=key;
      const top=add(row,'div','','rowTop');
      const label=add(top,'label',name), reset=add(top,'button');
      reset.innerHTML=icon('reset');
      reset.title=tr('复位','Reset')+' · '+name;
      reset.setAttribute('aria-label',reset.title);
      reset.onclick=()=>commit(key,base);
      const dock=add(top,'button','','dock');
      dock.innerHTML=icon('pin');
      top.prepend(dock);
      dock.onclick=()=>{
        if (favorites.has(key)) {
          favorites.delete(key);
          group.open=true;
        } else if (favorites.size<3) favorites.add(key);
        else { announce(tr('已固定三项，请先取消一项','Unpin a control first. Limit of three.')); return; }
        layoutControls();
        refresh();
        dock.focus({preventScroll:true});
        row.scrollIntoView({block:'nearest'});
      };
      const input=add(top,'input'), slider=add(row,'input'), warning=add(row,'small');
      input.type='number';
      label.htmlFor=input.id='value-'+key;
      slider.type='range';
      slider.title=tr('Shift 精调 · 双击复位','Shift fine drag · Double-click to reset');
      for(const n of [input,slider]) {
        Object.assign(n,{min,max,step});
        n.setAttribute('aria-label',name);
      }
      if (ramp) slider.style.setProperty('--ramp','linear-gradient(to right,'+ramp+')');
      warning.setAttribute('role','alert');
      warning.id='error-'+key;
      input.setAttribute('aria-describedby',warning.id);
      function clear() {
        if (input.getAttribute('aria-invalid')==='true') announce('');
        input.removeAttribute('aria-invalid');
        warning.textContent='';
      }
      row.show=value=>{
        clear();
        input.value=value.toFixed(step<1 ? 2 : 0);
        slider.value=value;
        const valueAt=50+100*(value-base)/(max-min);
        if (!ramp) slider.style.setProperty('--ramp','linear-gradient(to right,var(--rail) '+
          Math.min(valueAt,50)+'%,var(--accent) 0 '+Math.max(valueAt,50)+'%,var(--rail) 0)');
        reset.disabled=value===base;
        row.classList.toggle('changed',!reset.disabled);
      };
      function valid() {
        if (input.value && input.validity.valid) return true;
        input.setAttribute('aria-invalid','true');
        warning.textContent=tr('范围 ','Range ')+min+' – '+max+tr('，步长 ', ', step ')+step;
        return false;
      }
      input.validateDraft=valid;
      input.oninput=clear;
      input.onfocus=()=>input.select();
      input.onblur=()=>{
        if (valid()) commit(key,input.valueAsNumber);
        const message=input.hasAttribute('aria-invalid')?name+tr(' 未更新。',' unchanged. ')+warning.textContent:'';
        row.show(current.values[key]);
        if (message) announce(message);
      };
      input.onkeydown=e=>{
        if (e.key==='Escape') row.show(current.values[key]);
        if (e.key==='Escape' || (e.key==='Enter' && valid())) { e.preventDefault(); input.blur(); }
      };
      slider.onkeydown=e=>{
        if (gesture || scope.busy()) return;
        if (!['Home','End','ArrowRight','ArrowLeft','ArrowUp','ArrowDown'].includes(e.key)) return;
        e.preventDefault();
        const sign=['ArrowLeft','ArrowDown'].includes(e.key)?-1:1;
        const value=e.key==='Home'?min:e.key==='End'?max:current.values[key]+sign*step;
        commit(key,clamp(+value.toFixed(2),min,max));
      };
      slider.onchange=()=>{if(!gesture) commit(key,slider.valueAsNumber);};
      // A double-click on the track also produces two pointer-up events. Undo should
      // return to the value before either click, not to the temporary track position.
      let press, firstClick;
      label.title=tr('左右拖动调整 · 单击输入数值','Drag to adjust · Click to type');
      let scrubbed=false;
      label.onclick=e=>{if (scrubbed) e.preventDefault();};
      label.onpointerdown=slider.onpointerdown=e=>{
        if (gesture || !e.isPrimary || e.button!==0) return;
        e.preventDefault();
        slider.focus({preventScroll:true});
        press={owner:current,state:snapshot(current),series,redo:journal.redo,depth:journal.undo.length};
        const node=e.currentTarget;
        node.setPointerCapture(e.pointerId);
        scrubbed=false;
        const rect=slider.getBoundingClientRect();
        const grip=parseFloat(getComputedStyle(document.documentElement).fontSize)*.86;
        const pixels=rect.width-grip;
        const unit=(max-min)/pixels, value=current.values[key];
        const jump=min+unit*(e.clientX-rect.left-grip/2);
        const start=(node===label || fine || e.shiftKey || Math.abs(value-jump)<unit*9) ? value : jump;
        gesture={owner:current,key,node,row,id:e.pointerId,x:e.clientX,raw:start,unit};
        if (node===slider) moveSlider(e);
      };
      slider.onpointermove=moveSlider;
      label.onpointermove=e=>{
        if (gesture?.node!==label || Math.abs(e.clientX-gesture.x)<3 && !scrubbed) return;
        scrubbed=true;
        moveSlider(e);
      };
      label.onpointerup=slider.onpointerup=e=>{
        if (gesture?.id!==e.pointerId) return;
        if (gesture.cancelled) scrubbed=true;
        finishSlider(true);
        slider.blur();
      };
      label.onpointercancel=label.onlostpointercapture=slider.onpointercancel=slider.onlostpointercapture=e=>{
        if (gesture?.id===e.pointerId) {finishSlider(false);slider.blur();}
      };
      slider.onclick=e=>{if (e.detail===1) firstClick=press;};
      slider.ondblclick=()=>{
        if (firstClick?.owner!==current || firstClick.depth>journal.undo.length) return;
        if (journal.undo.slice(firstClick.depth).some(s=>s.frame!==current || s.key!==key)) return;
        journal.undo.length=firstClick.depth;
        Object.assign(current,firstClick.state);
        if (series!==firstClick.series) {
          series=firstClick.series;
          announce('');
        }
        journal.redo=firstClick.redo;
        if (current.values[key]===base) refresh();
        else commit(key,base);
      };
    }
  }
  layoutControls();
}
function moveSlider(e) {
  const g=gesture;
  if (g?.id!==e.pointerId || g.node!==e.currentTarget || g.cancelled || g.owner!==current) return;
  const [,,min,max,step]=fields[g.key];
  const slow=fine || e.shiftKey;
  const rate=slow?Math.min(g.unit/10,step):g.unit;
  g.raw=clamp(g.raw+(e.clientX-g.x)*rate,min,max);
  g.x=e.clientX;
  g.value=+(Math.round(g.raw/step)*step).toFixed(2);
  g.row.classList.toggle('fine',slow);
  g.row.show(g.value);
  paintEdits({...current.values,[g.key]:g.value});
}
function cancelSlider() {
  if (gesture) {
    gesture.cancelled=true;
    gesture.row.show(current.values[gesture.key]);
    paintEdits(current.values);
  }
}
function finishSlider(apply) {
  const g=gesture;
  if (!g) return;
  gesture=null;
  g.row.classList.remove('fine');
  if (apply && !g.cancelled && current===g.owner && g.value!==undefined) commit(g.key,g.value);
  else refresh();
}

function showScale(scale) {
  $('fit').textContent=scale===1 ? tr('适合','Fit') : +scale.toFixed(2)+'×';
  $('minus').disabled=scale===1;
  $('plus').disabled=scale===8;
}
const scope=inspector(showScale,pairMotion);
let previews=[];
function paintEdits(v) {
  for(const item of previews) previewLook(item.image,item.paper?{...v,paper:item.paper}:v);
  histogram(v);
}
function pane(f,values,pos,label='',live=false,paper=null) {
  const section=add($('stage'),'div','','pane');
  // Equal visible areas when both images are width-limited: area = width² / aspect.
  if (inPair() || (!library && !proof && mode==='ref')) section.style.flexGrow=Math.sqrt(crop(f).aspect);
  const node=add(section,'button','','view');
  node.setAttribute('aria-label',(label || filename(f))+tr(' · 单击缩放，拖动平移',' · Click to zoom, drag to pan'));
  const image=photo(node,f,values);
  if (live) {
    node.dataset.live='';
    previews.push({image,paper});
  }
  if (label) add(section,'span',label,'caption');
  if (paper) section.dataset.paper=paper;
  scope.bind(node,image,crop(f).aspect,pos);
}
function stage() {
  hidePeek();
  movingSplit=false;
  document.body.dataset.mode=library?'library':proof?'trial':mode;
  scope.clear();
  previews=[];
  $('stage').replaceChildren();
  $('proofBar').hidden=!proof;
  if (library) {
    showCull();
    return;
  }
  if (proof) {
    for (const paper of papers) pane(current,{...current.values,paper},proof.pos,'Kodak '+paper,true,paper);
  } else if (mode==='wipe') {
    pane(current,null,viewOf(current),tr('调整前','Before'));
    const original=$('stage').querySelector('.view');
    original.tabIndex=-1;
    original.setAttribute('aria-hidden','true');
    pane(current,current.values,viewOf(current),tr('当前','After'),true);
    installSplit();
  } else {
    if (mode==='before') pane(current,null,viewOf(current),tr('调整前','Before'));
    if (mode==='ref') pane(ref,ref.values,ref.pos,tr('固定参考 · ','Pinned · ')+num(ref.id));
    pane(current,current.values,viewOf(current),mode==='single'?'':tr('当前 · ','Current · ')+num(current.id),true);
  }
  scope.paint();
}
function choosePaper(paper) {
  if (!proof) { commit('paper',paper); return; }
  proof.candidate=paper;
  proofLabels();
}
function proofLabels() {
  const currentPaper=current.values.paper;
  $('hist').querySelector('small').textContent=tr('当前 ','Current ')+currentPaper+' · RGB';
  for (const p of papers) {
    const n=$('paper'+p);
    const selected=(proof?.candidate??current.values.paper)===p;
    pressed(n,selected);
    n.classList.toggle('applied',currentPaper===p);
    n.setAttribute('aria-label',p+(currentPaper===p ? tr(' 已应用',' applied') : proof ? tr(' 试印',' proof') : ''));
    n.title=(proof?tr('选择试印','Select proof'):tr('应用印片','Apply print'))+' · '+p;
    if (proof) {
      const s=$('stage').querySelector('[data-paper="'+p+'"]');
      s.classList.toggle('selected',selected);
      s.querySelector('.caption').textContent=(currentPaper===p?'✓  ':'')+current.values.stock+' / '+p+
        (current.values.paper===p?tr(' · 当前',' · Current'):tr(' · 试印',' · Proof'));
    }
  }
  if (proof) {
    $('apply').textContent=tr('采用 ','Apply ')+proof.candidate+'  ↵';
    $('apply').disabled=proof.candidate===current.values.paper;
    $('trial').title=tr('退出试印，保留其他调整','Exit proofs, keeping other edits');
  } else $('trial').title=tr('比较印片 · T','Compare prints · T');
}
function startProof() {
  if (library || proof) return;
  const candidate=papers.find(p=>p!==current.values.paper);
  proof={owner:current,candidate,pos:{...viewOf(current)},trigger:document.activeElement};
  render();
  if (!document.body.classList.contains('focus')) $('paper'+proof.candidate).focus();
  else $('stage').querySelector('.view').focus();
}
function exitProof(accept=false) {
  if (!proof) return;
  const {owner,candidate,trigger}=proof;
  proof=null;
  if (accept && owner===current) commit('paper',candidate);
  render();
  const restore=trigger!==document.body && trigger.isConnected && trigger.getClientRects().length && !trigger.disabled;
  if (restore) trigger.focus();
  else if ($('trial').getClientRects().length) $('trial').focus();
  else $('stage').querySelector('.view').focus();
}
function toggleMode(next) {
  if (library) return;
  proof=null;
  mode=mode===next?'single':next;
  render();
}

function thumb(f,grid) {
  const n=document.createElement('button');
  n.className='thumb';
  n.dataset.id=f.id;
  photo(n,f);
  add(n,'em',num(f.id));
  add(n,'span','','flag').innerHTML=icon('flag');
  add(n,'span','','status');
  add(n,'span','','badge');
  n.onclick=e=>{
    activate(f);
    if (!e.detail && library) openEditor();
  };
  if (grid) n.ondblclick=()=>{ if(current===f) openEditor(); };
  return n;
}
function drawStrip() {
  $('strip').replaceChildren(...list().map(f=>thumb(f,false)));
}
function reveal() {
  const n=$('strip').querySelector('[aria-current=true]');
  if (!n || !n.clientWidth) return;
  const b=n.getBoundingClientRect(), r=$('strip').getBoundingClientRect();
  if (b.left<r.left+3) $('strip').scrollLeft+=b.left-r.left-4;
  else if (b.right>r.right-3) $('strip').scrollLeft+=b.right-r.right+4;
}
new ResizeObserver(reveal).observe($('strip'));
function markThumbs() {
  for (const node of document.querySelectorAll('.thumb')) {
    const f=frames[Number(node.dataset.id)-1];
    node.setAttribute('aria-current',String(current===f));
    node.tabIndex=current===f && (!library || $('stage').contains(node)) ? 0 : -1;
    node.querySelector('.flag').hidden=!f.picked;
    const roles=[], badge=node.querySelector('.badge');
    badge.replaceChildren();
    if (stylePhoto===f) { roles.push(tr('定调','Style')); badge.innerHTML+=icon('pin'); }
    if (ref.id===f.id) { roles.push(tr('参考来源','Reference source')); badge.innerHTML+=icon('pair'); }
    badge.hidden=!roles.length;
    node.dataset.description=[num(f.id),f.picked?tr('已入选','Picked'):tr('未入选','Not picked'),...roles].join(' · ');
  }
  reveal();
}
function focusPhoto() {
  if (library && !onGrid()) {
    $('stage').querySelector('.pane:last-child .view')?.focus({preventScroll:true});
    return;
  }
  const area=library?'stage':'strip';
  const node=document.body.classList.contains('focus') ? $('focus') : $(area).querySelector('[aria-current=true]');
  node?.focus({preventScroll:true});
  if (library) node?.scrollIntoView({block:'nearest'});
  else reveal();
}
function activate(f) {
  if (!f || f===current || gesture || scope.busy()) return;
  if (inPair() && f===anchor) return swapPair();
  savePair();
  const returnFocus=library || $('strip').contains(document.activeElement) || document.activeElement.type==='range' ||
    !!document.activeElement.closest('aside');
  proof=null;
  current=f;
  if (!onGrid()) stage();
  updateContext();
  refresh();
  if (returnFocus) focusPhoto();
}
function move(by) {
  const set=candidates();
  activate(set[set.indexOf(current)+by]);
  if (library) focusPhoto();
}
function mark(on) {
  if (proof) return;
  const advance=library && autoAdvance;
  if (current.picked===on) {
    if (advance) move(1);
    return;
  }
  const pos=candidates().indexOf(current);
  const frame=current,before=selection();
  current.picked=on;
  if (!series && onlyPicks && !list().length) {
    onlyPicks=false;
    announce(tr('筛选内没有入选片，显示全部','No matching picks. Showing all.'));
  }
  if (!list().includes(current)) {
    current=candidates()[pos] || candidates().at(-1) || list()[0];
    announce(num(frame.id)+tr(' 已取消入选',' removed from picks'));
  } else if (advance) current=candidates()[pos+1] || current;
  record({kind:'pick',frame,on,before,after:selection()});
  drawStrip();
  render();
  focusPhoto();
}
function filter(on) {
  if (on && !picks().length) return;
  onlyPicks=on;
  if (!on || !list().length) progressFilter='all';
  proof=null;
  if (!list().includes(current)) current=list()[0];
  drawStrip();
  render();
  if (library) focusPhoto();
}
function openEditor() {
  if (!library) return;
  if (onGrid()) libraryScroll=$('stage').scrollTop;
  library=false;
  render();
  $('edit').focus();
}
function openLibrary() {
  if (!library) {
    proof=null;
    changeCull('grid');
  }
}
function setReference(f,pinned=true) {
  explicitRef=pinned;
  ref=shot(f);
  proof=null;
  mode='ref';
  render();
}
function focusMode() {
  const on=document.body.classList.toggle('focus');
  pressed($('focus'),on);
  if (on) {
    focusReturn=document.activeElement;
    focusOwner=current;
    $('focus').focus();
  } else if (current!==focusOwner) {
    focusPhoto();
  } else if (focusReturn?.isConnected && focusReturn!==document.body && focusReturn.getClientRects().length) {
    focusReturn.focus();
  } else $('focus').focus();
  reveal();
}
function updateContext() {
  $('name').textContent=filename(current);
  $('name').dataset.id=num(current.id);
  pressed($('library'),library);
  pressed($('edit'),!library);
  pressed($('pick'),current.picked);
  pressed($('focus'),document.body.classList.contains('focus'));
  pressed($('source'),stylePhoto===current);
  $('source').textContent=stylePhoto===current?tr('定调片','Source'):tr('设为定调','Set style');
  $('sync').textContent=tr('从 ','Sync from ')+num(stylePhoto.id)+tr(' 同步','');
  $('sync').insertAdjacentHTML('afterbegin',icon('copy'));
  $('sync').title=tr('选择性同步定调片 ','Copy selected fields from ')+num(stylePhoto.id);
  $('useStyle').textContent=tr('参考定调 ','Use ')+num(stylePhoto.id);
  $('source').insertAdjacentHTML('afterbegin',icon('pin'));
  pressed($('before'),!proof && mode==='before');
  pressed($('compare'),!proof && mode==='ref');
  pressed($('wipe'),!proof && mode==='wipe');
  pressed($('trial'),!!proof);
  $('trial').querySelector('span').textContent=proof?tr('退出试印','Exit'):tr('试印对照','Compare');
  $('left').querySelector('.railhead small').textContent=proof?tr('印片待确认','Proof mode'):tr('点选即用','Click to apply');
  for(const id of ['pick','deliver','source','sync','peek']) $(id).disabled=!!proof;
  $('all').textContent=tr('全部 ','All ')+frames.length;
  $('picked').textContent=tr('入选 ','Picks ')+picks().length;
  $('picked').insertAdjacentHTML('afterbegin',icon('flag'));
  pressed($('picked'),onlyPicks);
  pressed($('all'),!onlyPicks);
  $('picked').disabled=!picks().length;
  const set=candidates(), index=set.indexOf(current);
  $('prev').disabled=index===0;
  $('next').disabled=index===set.length-1;
  $('count').textContent=num(index+1)+' / '+num(set.length);
  $('ref').value=ref.id;
  $('refName').textContent=ref.values.stock+' / '+ref.values.paper;
  $('refPicture').replaceChildren();
  photo($('refPicture'),ref);
  markThumbs();
}
function refresh() {
  refreshHistory();
  reconcile();
  if (library) return;
  const v=current.values;
  $('recipe').textContent=tr('当前  ','Current  ')+v.stock+'   /   Kodak '+v.paper;
  const stale=changedRef();
  $('reference').classList.toggle('stale',stale);
  $('refState').textContent=stale?tr('来源已改 · 可更新','Edited · Refresh'):tr('已固定 · 只读','Pinned · Read only');
  $('refresh').disabled=!stale;
  previewLook($('strip').querySelector('[aria-current=true] .photo'),v);
  for(const n of $('stocks').children) {
    const stock=n.dataset.stock;
    pressed(n,v.stock===stock);
    const slot=n.querySelector('.stockImage');
    if (slot.firstChild?.dataset.frame!==String(current.id)) {
      slot.replaceChildren();
      photo(slot,current);
    }
    previewLook(slot.firstChild,{...v,stock});
  }
  proofLabels();
  for(const [key,row] of rows) row.show(v[key]);
  for(const [id,,,keys] of sections) {
    const count=keys.filter(k=>v[k]!==initial[k]).length;
    $(id).querySelector('summary small').textContent=count?count+tr(' 项已改',' changed'):'';
  }
  paintEdits(v);
}
function render() {
  document.body.classList.toggle('library',library);
  stage();
  updateContext();
  refresh();
}

function delivery(group) {
  const items=group?picks():[current];
  $('one').textContent=tr('当前照片 ','Current ')+num(current.id);
  $('many').textContent=tr('全部入选 ','All picks ')+picks().length;
  $('many').disabled=!picks().length;
  pressed($('one'),!group);
  pressed($('many'),group);
  const outside=!items.includes(current);
  $('scope').classList.toggle('warning',outside);
  $('scope').textContent=outside?num(current.id)+tr(' 不在本次清单内',' is outside the delivery list'):
    tr('当前清单共 ','Delivery list · ')+items.length+tr(' 张',' photos');
  $('scope').textContent+='　'+stageName('ok')+' '+items.filter(f=>f.progress==='ok').length+' / '+items.length;
  $('manifest').replaceChildren();
  for(const f of items) {
    const entry=add($('manifest'),'div','','manifest');
    photo(add(entry,'div','','mini'),f);
    const summary=add(entry,'div');
    add(summary,'b',num(f.id)+'　'+f.values.stock+' / '+f.values.paper+'　'+stageName(f.progress));
    add(summary,'small',f.values.output.toFixed(2)+' EV　'+f.values.temp+' K　'+tr('颗粒 ','Grain ')+f.values.grain);
  }
}

for(const [stock,[color]] of Object.entries(stocks)) {
  const button=add($('stocks'),'button');
  button.dataset.stock=stock;
  button.style.setProperty('--swatch',color);
  add(button,'span','','stockImage');
  add(button,'span',stock,'stockLabel');
  button.onclick=()=>commit('stock',stock);
}
for(const p of papers) {
  const n=add($('papers'),'button',p);
  n.id='paper'+p;
  n.onclick=()=>choosePaper(p);
}
for(const f of frames) $('ref').add(new Option(num(f.id),f.id));
$('ref').onchange=()=>setReference(frames[Number($('ref').value)-1]);
$('refresh').onclick=()=>setReference(ref.source,explicitRef);
$('pin').onclick=()=>setReference(current);
$('useStyle').onclick=()=>setReference(stylePhoto,false);
$('refPicture').onclick=()=>toggleMode('ref');
$('compare').onclick=()=>toggleMode('ref');
$('before').onclick=()=>toggleMode('before');
$('wipe').onclick=()=>toggleMode('wipe');
$('fine').onclick=()=>{fine=!fine;pressed($('fine'),fine);};
$('trial').onclick=()=>proof?exitProof():startProof();
$('apply').onclick=()=>exitProof(true);
$('cancel').onclick=()=>exitProof();
$('prev').onclick=()=>move(-1);
$('next').onclick=()=>move(1);
$('all').onclick=()=>filter(false);
$('picked').onclick=()=>filter(true);
$('source').onclick=setStyle;
$('pick').onclick=()=>mark(!current.picked);
$('library').onclick=openLibrary;
$('edit').onclick=openEditor;
$('undo').onclick=()=>historyAction('undo');
$('redo').onclick=()=>historyAction('redo');
$('gray').onclick=()=>pressed($('gray'),$('stage').classList.toggle('gray'));
$('plus').onclick=()=>scope.step(1);
$('minus').onclick=()=>scope.step(-1);
$('fit').onclick=scope.fit;
$('focus').onclick=focusMode;
$('settings').onclick=()=>$('prefs').showModal();
$('scale').onchange=e=>document.documentElement.style.setProperty('--size',parseInt(e.target.value,10)/100);
$('light').onchange=e=>document.documentElement.classList.toggle('light',e.target.checked);
$('language').onchange=e=>{
  document.documentElement.lang=e.target.value;
  translate();
  makeControls();
  render();
};
$('deliver').onclick=()=>{delivery(false);$('delivery').showModal();};
$('one').onclick=()=>delivery(false);
$('many').onclick=()=>delivery(true);
$('back').onclick=()=>$('delivery').close();

window.addEventListener('blur',()=>{finishSlider(false);scope.cancel();});
// Preserve the draft through pointerdown and suppress the following click.
// Otherwise blur would revert the value before the confirmation could check it.
for (const type of ['pointerdown','click']) document.addEventListener(type,e=>{
  const input=document.activeElement;
  if (!input.validateDraft || !e.target.closest('#confirmFrame,#skipFrame,#startSeries,#stopSeries,#deliver,#sync,#source')) return;
  if (input.validateDraft()) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  announce(tr('请先修正数值，或按 Esc 放弃输入','Correct the value or press Esc to discard it'));
},true);
document.addEventListener('pointerdown',e=>{
  if (gesture || scope.busy()) {
    e.preventDefault();
    e.stopPropagation();
  }
},true);
document.addEventListener('keydown',e=>{
  if (document.querySelector('dialog[open]') || e.isComposing || e.altKey) return;
  const key=e.key.toLowerCase();
  if (movingSplit) {
    e.preventDefault();
    return;
  }
  if (gesture || scope.busy()) {
    if (key==='escape') {cancelSlider();scope.cancel();}
    e.preventDefault();
    return;
  }
  if (e.target.closest('input[type=number],select,[contenteditable]')) return;
  // Holding Enter must never click the button to which a proof returned focus.
  if (e.repeat && !key.startsWith('arrow') && key!=='+' && key!=='-') {
    if (['enter',' ','p','u','t','r','y','escape'].includes(key)) e.preventDefault();
    return;
  }
  if (e.target.type==='range' && key.startsWith('arrow')) return;
  if (e.target.type==='range' && key==='escape') {
    focusPhoto();
    e.preventDefault();
    return;
  }
  if (e.ctrlKey || e.metaKey) {
    if (key==='z') $(e.shiftKey?'redo':'undo').click();
    else if (key==='b' && !library) focusMode();
    else return;
  } else if (!proof && ['g','e','b'].includes(key)) {
    changeCull(({g:'grid',e:'loupe',b:'pair'})[key]);
  } else if (inPair() && ['1','2','3'].includes(key)) decide(Number(key));
  else if (key==='x' && inPair()) swapPair();
  else if (key==='d' && inPair()) togglePan();
  else if (key==='s' && series && !library) skipFrame();
  else if (key==='l') toggleLock();
  else if (key==='c' && !library) confirmPhoto();
  else if (library && key==='enter' && (e.target===document.body || e.target.closest('.view'))) openEditor();
  else if (key==='pageup' || key==='pagedown') {
    if (!proof) move(key==='pageup'?-1:1);
  } else if (onGrid() && (key==='arrowup' || key==='arrowdown')) {
    move(key==='arrowup'?-3:3);
  } else if (key==='arrowleft' || key==='arrowright') {
    if (proof) {
      choosePaper(key==='arrowleft'?2383:2393);
      const option=$('paper'+proof.candidate);
      if (option.getClientRects().length) option.focus();
      else $('stage').querySelector('.view').focus();
    } else move(key==='arrowleft'?-1:1);
  } else if (key==='escape') {
    if (proof) exitProof();
    else if (library && !onGrid()) changeCull('grid');
    else if (library) openEditor();
    else if (document.body.classList.contains('focus')) focusMode();
    else if (mode!=='single') toggleMode(mode);
    else scope.fit();
  } else if (key==='p' || key==='u') mark(key==='p');
  else if (library && (onGrid() || !['0','+','=','-'].includes(key))) return;
  else if (key==='t') proof?exitProof():startProof();
  else if (key==='y') toggleMode('before');
  else if (key==='w') toggleMode('wipe');
  else if (key==='v') showPeek();
  else if (key==='r') toggleMode('ref');
  else if (key==='0') scope.fit();
  else if (key==='+' || key==='=') scope.step(1);
  else if (key==='-') scope.step(-1);
  else if (key==='enter' && proof && (e.target===document.body || e.target.closest('.view') ||
    e.target.id==='paper'+proof.candidate || e.target.type==='range')) {
    if (proof.candidate!==current.values.paper) exitProof(true);
  } else return;
  e.preventDefault();
});
grainTexture();
installWorkflow();
installSeries();
installCopy();
installPeek();
translate();
makeControls();
drawStrip();
render();
