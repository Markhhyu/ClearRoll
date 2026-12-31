'use strict';
// The fixed culling photo, frozen color reference and editable style source have
// separate lifetimes. A locked camera shares normalized position, never pixels.
let cullMode='grid', anchor=null, locked=null, autoAdvance=false, explicitRef=false;
const inPair=()=>library && cullMode==='pair';
const onGrid=()=>library && cullMode==='grid';
const viewOf=f=>inPair() && f===anchor ? f.pos : locked || f.pos;
const candidates=()=>list().filter(f=>!inPair() || f!==anchor);

function changeCull(next) {
  if (proof || (next==='pair' && list().length<2)) return;
  if (onGrid()) libraryScroll=$('stage').scrollTop;
  if (next==='pair' && !inPair()) {
    anchor=current;
    locked??={...current.pos};
    Object.assign(anchor.pos,locked);
    linkPan=true;
    const set=list(),i=set.indexOf(anchor);
    current=set[i+1] || set[i-1];
  }
  cullMode=next;
  library=true;
  document.body.classList.remove('focus');
  render();
  focusPhoto();
}
function swapPair() {
  if (!inPair()) return;
  savePair();
  [anchor,current]=[current,anchor];
  if (locked) Object.assign(locked,current.pos);
  render();
  focusPhoto();
}
function showCull() {
  if (inPair() && (anchor===current || !list().includes(anchor))) cullMode='loupe';
  document.body.dataset.cull=cullMode;
  if (onGrid()) {
    for(const f of list()) $('stage').append(thumb(f,true));
    $('stage').scrollTop=libraryScroll;
    return;
  }
  const label=f=>num(f.id)+(f.picked?tr('  ·  已入选','  ·  Picked'):'');
  if (inPair()) pane(anchor,anchor.values,viewOf(anchor),tr('左侧固定  ·  ','Fixed  ·  ')+label(anchor));
  pane(current,current.values,viewOf(current),inPair()?tr('当前候选  ·  ','Candidate  ·  ')+label(current):'');
  scope.paint();
}
function toggleLock() {
  if (onGrid() || proof) return;
  if (locked) {
    Object.assign(current.pos,locked);
    locked=null;
  } else {
    locked={...current.pos};
    if (inPair()) anchor.pos.scale=locked.scale;
  }
  render();
  if (library) focusPhoto();
  if (inPair()) announce(locked?tr('倍率联动，保留取景中心','Zoom linked. Centers preserved.'):tr('两张照片可独立缩放','Independent zoom'));
  else announce(locked?tr('换片保持倍率和取景位置','Keep zoom and position across photos'):tr('各张独立取景','Independent zoom and position'));
}
function setStyle() {
  stylePhoto=current;
  if (!explicitRef) ref=shot(current);
  render();
  announce((explicitRef?tr('定调已更新，保留固定参考 ','Style set. Kept reference '):tr('定调与参考已设为 ','Style and reference set to '))+num(ref.id));
}

const stages={
  all:['全部进度','All stages'],pending:['未确认','Pending'],raw:['未调整','Untouched'],
  sync:['已同步','Synced'],edit:['已微调','Adjusted'],review:['待复核','Recheck'],ok:['已确认','Confirmed']
};
const stageName=id=>tr(...stages[id]);
let progressFilter='all';
const matches=(f,id)=>id==='all' || (id==='pending'?f.progress!=='ok':f.progress===id);
const pool=()=>onlyPicks?picks():frames;
const selection=()=>({frame:current,filter:onlyPicks,progressFilter,series,anchor,cullMode,
  pairView:inPair()?{left:{...anchor.pos},right:{...viewOf(current)}}:null});
function filterProgress(id) {
  if (proof || !pool().some(f=>matches(f,id))) return;
  progressFilter=id;
  if (!list().includes(current)) current=list()[0];
  drawStrip();
  render();
  focusPhoto();
}
function reconcile() {
  // Editing a filtered frame must not switch under the pointer. Keep the photo
  // in view and disclose the filter change. Only explicit decisions advance.
  if (!series && !matches(current,progressFilter)) {
    progressFilter='all';
    announce(tr('保留当前照片，已显示全部进度','Showing all stages to keep this photo in view'));
  }
  const nodes=$('strip').children,set=list();
  if (nodes.length!==set.length || set.some((f,i)=>nodes[i].dataset.id!==String(f.id))) {
    drawStrip();
    updateContext();
  }
  updateWorkflow();
}
function updateWorkflow() {
  for (const option of $('progress').options) {
    const count=pool().filter(f=>matches(f,option.value)).length;
    option.disabled=!count;
    option.textContent=stageName(option.value)+'  '+count;
  }
  $('progress').value=progressFilter;
  $('progress').disabled=!!proof;
  const ok=current.progress==='ok';
  $('progressName').textContent=stageName(current.progress);
  $('confirmFrame').querySelector('span').textContent=ok?tr('取消确认','Reopen'):tr('确认本张','Confirm');
  pressed($('confirmFrame'),ok);
  $('confirmFrame').disabled=!!proof;
  for (const node of document.querySelectorAll('.thumb')) {
    const f=frames[Number(node.dataset.id)-1];
    const status=node.querySelector('.status');
    status.dataset.progress=f.progress;
    status.hidden=f.progress==='raw';
    status.textContent=({edit:'✎',sync:'↗',review:'!',ok:'✓'})[f.progress] || '';
    node.title=node.dataset.description+' · '+stageName(f.progress);
    node.setAttribute('aria-label',node.title);
    node.classList.toggle('anchor',inPair() && f===anchor);
  }
  for (const id of ['grid','loupe','pair']) pressed($(id),cullMode===id);
  $('pair').disabled=list().length<2;
  $('swapPair').hidden=!inPair();
  $('lockView').disabled=!!proof;
  pressed($('lockView'),!!locked);
  pressed($('autoNext'),autoAdvance);
  renderDecisions();
  renderSeries();
}
function confirmPhoto() {
  if (library || proof) return;
  const frame=current,on=frame.progress!=='ok';
  const progress=on?'ok':frame.prior;
  if (on) keepSeries(progress);
  const before=selection(),pos=list().indexOf(frame);
  const changes=[{frame,before:{progress:frame.progress,prior:frame.prior},
    after:{progress,prior:on?frame.progress:null}}];
  applyChanges(changes,'after');
  if (series) {
    if (on) advanceSeries(frame,false);
  } else if (!list().length) {
    const finished=pool().every(f=>f.progress==='ok');
    progressFilter='all';
    announce(finished?tr('当前范围已全部确认','All photos in scope confirmed'):tr('当前筛选已完成，已显示全部进度','Filter complete. Showing all stages'));
  } else if (!list().includes(current)) current=list()[pos] || list()[0];
  record({kind:'approve',frame,on,changes,before,after:selection()});
  drawStrip();
  render();
  focusPhoto();
}
function commitCopy(sourceFrame,changes) {
  if (!changes.length) return;
  const before=progressFilter;
  applyChanges(changes,'after');
  // Establish one scope before rebuilding either the grid or strip.
  if (!matches(current,progressFilter)) progressFilter='all';
  record({kind:'sync',source:sourceFrame,frame:changes[0].frame,changes,
    cursor:current,beforeFilter:before,afterFilter:progressFilter});
  $('copyDialog').close();
  drawStrip();
  render();
  focusPhoto();
  const changed=before!==progressFilter?tr('　显示全部进度','　All stages'):'';
  announce(tr('已同步 ','Synced ')+changes.map(c=>num(c.frame.id)).join(' · ')+changed+tr('　Ctrl Z 整组撤销','　Ctrl Z to undo'));
}

// Holding the eye temporarily removes only this section, including pinned
// parameters. No values, manual flags, proof selection or history are changed.
let heldGroup=null;
function releaseGroup() {
  if (!heldGroup) return;
  pressed(heldGroup,false);
  heldGroup=null;
  paintEdits(current.values);
}
function groupEye(summary,keys,name) {
  const eye=add(summary,'button','','bypass');
  eye.innerHTML=icon('eye');
  eye.title=tr('按住查看关闭这组调整的效果 · ','Hold to bypass · ')+name;
  eye.setAttribute('aria-label',eye.title);
  pressed(eye,false);
  function hold() {
    if (heldGroup || gesture || scope.busy()) return;
    heldGroup=eye;
    pressed(eye,true);
    const v={...current.values};
    for (const key of keys) v[key]=initial[key];
    paintEdits(v);
  }
  eye.onclick=e=>{e.preventDefault();e.stopPropagation();};
  eye.onpointerdown=e=>{
    if (e.button!==0 || !e.isPrimary) return;
    eye.setPointerCapture(e.pointerId);
    hold();
  };
  eye.onpointerup=eye.onpointercancel=eye.onlostpointercapture=eye.onblur=releaseGroup;
  eye.onkeydown=e=>{
    if (e.key===' ' || e.key==='Enter') {
      e.preventDefault();
      e.stopPropagation();
      hold();
    }
  };
  eye.onkeyup=e=>{if (e.key===' ' || e.key==='Enter') releaseGroup();};
}
function installWorkflow() {
  for (const event of ['keydown','pointerdown','click']) document.addEventListener(event,e=>{
    if (!heldGroup) return;
    if (e.key==='Escape') releaseGroup();
    e.preventDefault();
    e.stopImmediatePropagation();
  },true);
  window.addEventListener('blur',releaseGroup);
  for (const id of ['grid','loupe','pair']) $(id).onclick=()=>changeCull(id);
  $('swapPair').onclick=swapPair;
  $('lockView').onclick=toggleLock;
  $('autoNext').onclick=()=>{
    autoAdvance=!autoAdvance;
    pressed($('autoNext'),autoAdvance);
    focusPhoto();
  };
  for (const id of Object.keys(stages)) $('progress').add(new Option(stageName(id),id));
  $('progress').onchange=e=>filterProgress(e.target.value);
  $('confirmFrame').onclick=confirmPhoto;
  $('stripSize').onchange=e=>{
    document.body.dataset.strip=e.target.value;
    requestAnimationFrame(reveal);
  };
  $('compact').onchange=e=>document.body.classList.toggle('compact',e.target.checked);
}
