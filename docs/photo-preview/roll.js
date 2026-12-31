'use strict';
// One chronological history for the in-memory roll. A step records only the photos
// it touched, so undo never recomputes a sync from a possibly different source.
const journal={undo:[],redo:[]};
function record(step) {
  journal.undo.push(step);
  journal.redo=[];
}
function stepName(step) {
  if (step.kind==='duel') return tr('比选保留 ','Keep ')+step.kept;
  if (step.kind==='defer') return tr('跳过 ','Skip ')+num(step.frame.id);
  if (step.kind==='pick') return num(step.frame.id)+' '+(step.on?tr('入选','Pick'):tr('取消入选','Unpick'));
  if (step.kind==='approve') return num(step.frame.id)+' '+(step.on?tr('确认','Confirm'):tr('取消确认','Reopen'));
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
function snapshot(frame) { return {values:frame.values,manual:frame.manual,progress:frame.progress,prior:frame.prior}; }
function changeFrame(frame,after,kind='sync') {
  const progress=['ok','review'].includes(frame.progress)?'review':kind;
  return {frame,before:snapshot(frame),after:{...after,progress,prior:null}};
}
function applyChanges(changes,side) {
  for (const change of changes) Object.assign(change.frame,change[side]);
}
function restoreSelection(frame,filter,stageFilter=progressFilter) {
  if (series && !series.photos.includes(frame)) series=null;
  if (!series) {
    progressFilter=matches(frame,stageFilter)?stageFilter:'all';
    onlyPicks=filter && frame.picked;
  }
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
  const decision=['pick','approve','duel','defer'].includes(step.kind);
  const expected=decision ? step[undo?'after':'before'].frame : step.frame;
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
  if (decision) {
    if (step.kind==='pick') step.frame.picked=undo?!step.on:step.on;
    else if (step.changes) applyChanges(step.changes,side);
    const state=step[side];
    if (series && series.photos===state.series?.photos) series=state.series;
    if (step.kind==='duel' && library) {
      anchor=state.anchor;
      cullMode=state.cullMode;
      if (state.pairView) {
        Object.assign(anchor.pos,state.pairView.left);
        Object.assign(locked || state.frame.pos,state.pairView.right);
        if (locked) anchor.pos.scale=locked.scale;
      } else if (locked) Object.assign(locked,state.frame.pos);
    }
    restoreSelection(state.frame,state.filter,state.progressFilter);
  } else {
    applyChanges(step.changes,side);
    if (!related) restoreSelection(step.frame,onlyPicks);
    else if (step.kind==='sync' || library || progressFilter!=='all') {
      if (!series && step.kind==='sync' && step.cursor===current && progressFilter===(undo?step.afterFilter:step.beforeFilter)) {
        progressFilter=undo?step.beforeFilter:step.afterFilter;
      }
      if (!series && !matches(current,progressFilter)) progressFilter='all';
      drawStrip();
      render();
      if (library) focusPhoto();
    } else refresh();
  }
  announce((undo?tr('已撤销 ','Undone '):tr('已重做 ','Redone '))+stepName(step));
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
