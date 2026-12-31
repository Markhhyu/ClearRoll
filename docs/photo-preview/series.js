'use strict';
// A series fixes membership and order only. Photos are live so a new edit,
// undo or sync is visible immediately. No separate copy of the recipe exists.
let series=null;
const unfinished=()=>series.photos.filter(f=>f.progress!=='ok');
const deferred=()=>unfinished().filter(f=>series.skipped.has(f));
function beginSeries() {
  if (series || library || proof) return;
  series={photos:list(),skipped:new Set()};
  render();
  focusPhoto();
}
function keepSeries(progress) {
  if (series || library || matches({progress},progressFilter) || progressFilter==='pending') return;
  series={photos:list(),skipped:new Set()};
  announce(tr('已固定原筛选顺序 · 连续精修 ','Original order kept · Series of ')+series.photos.length);
}
function finishSeries() {
  if (!series || proof) return;
  const left=unfinished().length;
  series=null;
  // Never silently switch frames when returning to a changed filter.
  if (!pool().includes(current)) onlyPicks=false;
  if (!matches(current,progressFilter)) progressFilter='all';
  drawStrip();
  render();
  focusPhoto();
  announce(left?tr('本组仍有 ','Still pending · ')+left+tr(' 张未确认',''):tr('本组已全部确认','Series confirmed'));
}
function afterCurrent(set,frame=current) {
  const i=series.photos.indexOf(frame);
  return set.find(f=>series.photos.indexOf(f)>i) || set[0];
}
function advanceSeries(frame,skip) {
  const skipped=new Set(series.skipped);
  if (skip) skipped.add(frame);
  else skipped.delete(frame);
  series={...series,skipped};
  const remaining=unfinished();
  const regular=remaining.filter(f=>!skipped.has(f));
  const next=afterCurrent(regular.length?regular:remaining,frame);
  if (next) current=next;
  if (!remaining.length) announce(tr('本组已全部确认，可结束精修','All confirmed. End the series when ready.'));
  else if (!regular.length) announce(tr('回看跳过的照片 · ','Review skipped · ')+remaining.length);
}
function skipFrame() {
  if (!series || proof || library || current.progress==='ok' || series.skipped.has(current)) return;
  const frame=current,before=selection();
  advanceSeries(frame,true);
  record({kind:'defer',frame,before,after:selection()});
  render();
  focusPhoto();
}
function renderSeries() {
  const active=!!series;
  document.body.classList.toggle('series',active);
  $('startSeries').hidden=active;
  $('startSeries').disabled=!!proof;
  $('seriesInfo').hidden=!active;
  $('skipFrame').hidden=$('revisit').hidden=!active || library;
  $('source').hidden=$('sync').hidden=active;
  $('stopSeries').disabled=!!proof;
  if (!series) return;
  const total=series.photos.length, todo=unfinished().length, late=deferred();
  $('seriesCount').textContent=stageName('ok')+' '+(total-todo)+' / '+total+tr('　剩余 ','　Left ')+todo;
  $('seriesInfo').style.setProperty('--done',100*(total-todo)/total+'%');
  $('revisit').textContent=tr('待回看 ','Skipped ')+late.length;
  $('revisit').disabled=!!proof || !late.length;
  $('skipFrame').disabled=!!proof || current.progress==='ok' || late.includes(current);
  if (current.progress!=='ok') {
    $('confirmFrame').querySelector('span').textContent=todo<=1?tr('确认末张','Confirm last'):tr('确认并前进','Confirm & next');
    if (late.includes(current)) $('progressName').textContent=tr('待回看','Skipped');
  }
  for (const item of document.querySelectorAll('.thumb')) {
    const f=frames[Number(item.dataset.id)-1];
    if (!late.includes(f)) continue;
    const status=item.querySelector('.status');
    status.hidden=false;
    status.textContent='Ⅱ';
    item.title+=' · '+tr('待回看','Skipped');
    item.setAttribute('aria-label',item.title);
  }
}

// The anchor and candidate retain separate centers. Linking moves them by
// equal normalized displacements, never by copying one absolute position.
let linkPan=true;
function pairMotion(pos,from) {
  if (!inPair()) return;
  const other=pos===anchor.pos?viewOf(current):anchor.pos;
  if (locked) other.scale=pos.scale;
  if (linkPan) {
    for (const key of ['x','y']) other[key]=clamp(other[key]+pos[key]-from[key],0,1);
  }
}
function togglePan() {
  if (!inPair()) return;
  linkPan=!linkPan;
  pressed($('linkPan'),linkPan);
  focusPhoto();
  announce(linkPan?tr('保留两图的相对位置','Relative positions linked'):tr('可分别拖动两张照片','Drag each photo independently'));
}
function savePair() {
  if (locked && inPair()) Object.assign(current.pos,locked);
}
function decide(which) {
  if (!inPair()) return;
  const left=anchor,right=current;
  const before=selection(),winner=which===2?right:left;
  const set=list(),last=Math.max(set.indexOf(left),set.indexOf(right));
  const next=set[last+1];
  savePair();
  const changes=[left,right].map(f=>({
    frame:f,before:{picked:f.picked},after:{picked:f===winner || which===3}
  }));
  applyChanges(changes,'after');
  if (next) {
    anchor=winner;
    current=next;
  } else {
    current=winner;
    cullMode='loupe';
    if (locked) Object.assign(locked,winner.pos);
  }
  const kept=(which===3?[left,right]:[winner]).map(f=>num(f.id)).join(' · ');
  record({kind:'duel',frame:right,changes,before,after:selection(),kept});
  drawStrip();
  render();
  focusPhoto();
  announce((next?tr('保留 ','Kept '):tr('本轮比选结束 · 保留 ','Comparison complete · Kept '))+kept);
}
function renderDecisions() {
  $('decide').hidden=!inPair();
  pressed($('linkZoom'),!!locked);
  pressed($('linkPan'),linkPan);
  if (!inPair()) return;
  for (const [id,keep,drop] of [['keepLeft',anchor,current],['keepRight',current,anchor]]) {
    $(id).title=tr('保留 ','Keep ')+num(keep.id)+tr('，取消入选 ',' · Unpick ')+num(drop.id);
  }
  $('keepBoth').title=tr('两张均入选，左片继续比选','Pick both and keep the left as reference');
}
function installSeries() {
  $('startSeries').onclick=beginSeries;
  $('stopSeries').onclick=finishSeries;
  $('skipFrame').onclick=skipFrame;
  $('revisit').onclick=()=>{activate(afterCurrent(deferred()));focusPhoto();};
  $('linkZoom').onclick=toggleLock;
  $('linkPan').onclick=togglePan;
  for (const [i,id] of ['keepLeft','keepRight','keepBoth'].entries()) $(id).onclick=()=>decide(i+1);
}
