'use strict';
// One chronological history for the in-memory roll. A step records only the photos
// it touched, so undo never recomputes a sync from a possibly different source.
const journal={undo:[],redo:[]};
function record(step) {
  journal.undo.push(step);
  journal.redo=[];
}
function stepName(step) {
  if (step.kind==='pick') return num(step.frame.id)+' '+(step.on?tr('入选','Pick'):tr('取消入选','Unpick'));
  if (step.kind==='sync') return tr('同步 ','Sync ')+step.changes.map(c=>num(c.frame.id)).join(' · ');
  const key=step.key;
  return num(step.frame.id)+' '+fieldName(key);
}
function fieldName(key) {
  if (key==='stock') return tr('胶片','Film');
  if (key==='paper') return tr('印片','Print');
  return tr(fields[key][0],fields[key][1]);
}
function refreshHistory() {
  for (const action of ['undo','redo']) {
    const step=journal[action].at(-1),button=$(action);
    const label=(action==='undo'?tr('撤销','Undo'):tr('重做','Redo'))+(step?' '+stepName(step):'');
    button.disabled=!step || (!!proof && (step.kind!=='edit' || step.frame!==current));
    button.title=label+(action==='undo'?' · Ctrl Z':' · Ctrl Shift Z');
    button.setAttribute('aria-label',button.title);
    if (action==='undo') button.querySelector('span').textContent=step?label:'';
  }
}
function snapshot(frame) { return {values:frame.values,manual:frame.manual}; }
function changeFrame(frame,after) {
  return {frame,before:snapshot(frame),after};
}
function applyChanges(changes,side) {
  for (const change of changes) Object.assign(change.frame,change[side]);
}
function restoreSelection(frame,filter) {
  onlyPicks=filter && !!picks().length && frame.picked;
  current=frame;
  drawStrip();
  render();
  focusPhoto();
}
function historyAction(action,confirmed=false) {
  const step=journal[action].at(-1);
  if (!step || $(action).disabled) return;
  const undo=action==='undo';
  const side=undo?'before':'after';
  const expected=step.kind==='pick' ? step[undo?'after':'before'].frame : step.frame;
  const related=expected===current || (step.kind==='sync' &&
    (step.source===current || step.changes.some(c=>c.frame===current)));
  if (!confirmed && !related) {
    $('historyTitle').textContent=$(action).getAttribute('aria-label').split(' · Ctrl')[0];
    $('continueHistory').onclick=e=>{
      e.preventDefault();
      $('confirmHistory').close();
      if (journal[action].at(-1)===step) historyAction(action,true);
    };
    $('confirmHistory').showModal();
    return;
  }
  journal[action].pop();
  journal[undo?'redo':'undo'].push(step);
  if (step.kind==='pick') {
    step.frame.picked=undo?!step.on:step.on;
    restoreSelection(step[side].frame,step[side].filter);
  } else {
    applyChanges(step.changes,side);
    if (!related) restoreSelection(step.frame,onlyPicks);
    else if (step.kind==='sync' || library) {
      drawStrip();
      render();
    } else refresh();
  }
  announce((undo?tr('已撤销 ','Undone '):tr('已重做 ','Redone '))+stepName(step));
}

// A native modal freezes the source, selected targets and edits behind the review.
// Manual protection follows the edited field, even after a hand edit back to zero.
const copyFields=['stock','paper','grain','contrast','saturation','highlights','shadows','temp','tint','output','negative','print'];
const defaults=new Set(['stock','paper','grain']);
let copySource,copyTargets,copyPlan;
function fieldValue(key,value) {
  if (key==='stock'||key==='paper') return String(value);
  return value.toFixed(fields[key][4]<1?2:0)+(fields[key][6]?' '+fields[key][6]:'');
}
function checkBox(parent,value,on,cls) {
  const label=add(parent,'label','',cls);
  const input=add(label,'input');
  input.type='checkbox';
  input.value=value;
  input.checked=on;
  input.onchange=copySummary;
  return {input,label};
}
function openCopy() {
  if (proof) return;
  copySource=stylePhoto;
  copyTargets=list().filter(f=>f!==copySource);
  $('copyFrom').replaceChildren();
  photo(add($('copyFrom'),'div','','mini'),copySource);
  add($('copyFrom'),'b',tr('定调片 ','Source ')+num(copySource.id)+'　'+copySource.values.stock+' / '+copySource.values.paper);
  add($('copyFrom'),'small',tr('仅复制勾选项 · 来源不变','Copy checked fields only'));
  $('targets').replaceChildren();
  for(const f of copyTargets) {
    const {label}=checkBox($('targets'),f.id,false,'target');
    photo(add(label,'span','','mini'),f);
    add(label,'span',num(f.id)+(f.picked?tr(' 入选',' Pick'):''));
  }
  $('options').replaceChildren();
  for(const key of copyFields) {
    const {label}=checkBox($('options'),key,defaults.has(key),'option');
    add(label,'span',fieldName(key));
    add(label,'small',fieldValue(key,copySource.values[key]));
  }
  $('override').checked=false;
  $('pickTargets').disabled=!copyTargets.some(f=>f.picked);
  editCopy();
  $('copyDialog').showModal();
}
function editCopy() {
  copyPlan=null;
  $('copyTitle').textContent=tr('同步定调','Copy style');
  for (const id of ['reviewCopy','changeCopy','applyCopy']) $(id).hidden=true;
  for (const id of ['chooseCopy','checkCopy']) $(id).hidden=false;
  copySummary();
}
function copySummary() {
  const targets=$('targets').querySelectorAll(':checked').length;
  const options=$('options').querySelectorAll(':checked').length;
  $('copyCount').textContent=copyTargets.length ?
    targets+tr(' 张 · ',' photos · ')+options+tr(' 项',' fields') :
    tr('当前筛选没有其他照片，可切到「全部」','No other photos here. Try All.');
  $('checkCopy').disabled=!targets || !options;
}
function checkCopy() {
  const keys=Array.from($('options').querySelectorAll(':checked'),n=>n.value);
  const selected=new Set(Array.from($('targets').querySelectorAll(':checked'),n=>Number(n.value)));
  copyPlan=[];
  $('changes').replaceChildren();
  $('copyTitle').textContent=tr('核对改动','Review changes');
  for(const f of copyTargets) {
    if (!selected.has(f.id)) continue;
    const values={...f.values},manual=new Set(f.manual),diff=[],skipped=[];
    for (const key of keys) {
      const old=values[key],next=copySource.values[key];
      if (old===next) continue;
      if (manual.has(key) && !$('override').checked) {
        skipped.push(fieldName(key));
        continue;
      }
      diff.push((manual.has(key)?tr('覆盖手改 ','Replace manual '):'')+fieldName(key)+' '+fieldValue(key,old)+' → '+fieldValue(key,next));
      values[key]=next;
      manual.delete(key);
    }
    const item=add($('changes'),'div','','change');
    add(item,'b',num(f.id));
    photo(add(item,'span','','mini'),f);
    add(item,'span','→');
    photo(add(item,'span','','mini'),f,values);
    const description=add(item,'div');
    add(description,'span',diff.join('　')||tr('无改动','Unchanged'));
    if (skipped.length) add(description,'small',tr('保留手改 · ','Kept manual · ')+skipped.join(' / '),'warning');
    if (diff.length) copyPlan.push(changeFrame(f,{values,manual}));
  }
  for (const id of ['reviewCopy','changeCopy','applyCopy']) $(id).hidden=false;
  for (const id of ['chooseCopy','checkCopy']) $(id).hidden=true;
  $('changes').scrollTop=0;
  $('copyCount').textContent=copyPlan.length?tr('可整步撤销','Undo as one step'):
    tr('所选项目已一致或受手改保护','Selected fields match or are protected');
  $('applyCopy').disabled=!copyPlan.length;
  $('applyCopy').textContent=copyPlan.length?tr('同步到 ','Apply to ')+copyPlan.length+tr(' 张',' photos'):
    tr('无需同步','No changes');
  $('changeCopy').focus();
}
function applyCopy() {
  if (!copyPlan?.length) return;
  const step={kind:'sync',source:copySource,frame:copyPlan[0].frame,changes:copyPlan};
  applyChanges(copyPlan,'after');
  record(step);
  copyPlan=null;
  $('copyDialog').close();
  drawStrip();
  render();
  announce(tr('已','Applied · ')+stepName(step));
}
function installCopy() {
  $('sync').onclick=openCopy;
  $('pickTargets').onclick=()=>selectTargets(true);
  $('clearTargets').onclick=()=>selectTargets(false);
  function selectTargets(picked) {
    for (const n of $('targets').querySelectorAll('input')) n.checked=picked && frames[Number(n.value)-1].picked;
    copySummary();
  }
  $('changeCopy').onclick=editCopy;
  $('checkCopy').onclick=checkCopy;
  $('applyCopy').onclick=applyCopy;
}

// A movable split uses a single camera for the original and current frame.
let split=50, movingSplit=false;
function installSplit() {
  const divider=add($('stage'),'div','','divider');
  divider.tabIndex=0;
  divider.setAttribute('role','slider');
  divider.setAttribute('aria-label',tr('前后分隔线','Before and after divider'));
  divider.setAttribute('aria-valuemin','2');
  divider.setAttribute('aria-valuemax','98');
  function set(value) {
    split=clamp(Math.round(value),2,98);
    divider.setAttribute('aria-valuenow',split);
    $('stage').style.setProperty('--split',split+'%');
  }
  function move(e) {
    const r=divider.parentElement.getBoundingClientRect();
    set((e.clientX-r.left)/r.width*100);
  }
  divider.onpointerdown=e=>{
    if (!e.isPrimary || e.button!==0) return;
    divider.setPointerCapture(e.pointerId);
    movingSplit=true;
    move(e);
  };
  divider.onpointermove=e=>{if(divider.hasPointerCapture(e.pointerId)) move(e);};
  divider.onlostpointercapture=divider.onpointercancel=()=>{movingSplit=false;};
  divider.ondblclick=()=>set(50);
  divider.onkeydown=e=>{
    const next={ArrowLeft:split-2,ArrowRight:split+2,Home:2,End:98}[e.key];
    if (next===undefined) return;
    set(next);
    e.stopPropagation();
    e.preventDefault();
  };
  set(split);
}
function showPeek() {
  if (library || proof || $('peekSheet') || gesture || scope.busy()) return;
  const sheet=add($('stage'),'div','','peekSheet');
  sheet.id='peekSheet';
  photo(sheet,ref);
  add(sheet,'span',tr('固定参考 · ','Pinned · ')+num(ref.id),'peekLabel');
  pressed($('peek'),true);
}
function hidePeek() {
  $('peekSheet')?.remove();
  pressed($('peek'),false);
}
function installPeek() {
  const button=$('peek');
  // Block input before focused sliders or buttons can process it behind the reference.
  const guard=e=>{
    if (!$('peekSheet')) return;
    if (e.key==='Escape') hidePeek();
    e.preventDefault();
    e.stopImmediatePropagation();
  };
  for (const type of ['pointerdown','click','dblclick','keydown']) document.addEventListener(type,guard,true);
  button.onpointerdown=e=>{
    if (!e.isPrimary || e.button!==0) return;
    button.setPointerCapture(e.pointerId);
    showPeek();
  };
  button.onpointerup=button.onpointercancel=button.onlostpointercapture=hidePeek;
  button.onkeydown=e=>{if (e.key===' '||e.key==='Enter') {e.preventDefault();showPeek();}};
  window.addEventListener('keyup',e=>{
    if (e.key.toLowerCase()==='v' || (e.target===button && [' ','Enter'].includes(e.key))) hidePeek();
  });
  window.addEventListener('blur',hidePeek);
}
function grainTexture() {
  // Fixed, synthetic grain for preview only. Never randomize it during a drag.
  const tile=document.createElement('canvas');
  tile.width=tile.height=164;
  const ctx=tile.getContext('2d'),data=ctx.createImageData(tile.width,tile.height);
  let seed=23;
  for (let i=0;i<data.data.length;i+=4) {
    seed=1664525*seed+1013904223>>>0;
    data.data.fill(seed>>>24,i,i+3);
    data.data[i+3]=255;
  }
  ctx.putImageData(data,0,0);
  document.documentElement.style.setProperty('--texture','url("'+tile.toDataURL()+'")');
}
