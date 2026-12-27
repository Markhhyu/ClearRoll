'use strict';

const $ = id => document.getElementById(id);
const all = Array.from({length: 100}, (_,i) => i + 1);
const scene = {
  current: 1, source: null, reference: null, follow: true, selected: new Set(), filter: 'all',
  targets: [], mode: 'A', wide: false, holding: false,
  changes: new Map(), history: [], trial: null, english: false, canvas: 0,
};
const t = (cn,en) => scene.english ? en : cn;
const no = id => id ? String(id).padStart(2,'0') : '—';
const val = id => scene.changes.get(id) ?? {};
const group = () => all.filter(i => scene.selected.has(i));
const visible = () => all.filter(i => {
  if (scene.filter === 'all') return true;
  if (!scene.selected.has(i)) return false;
  if (scene.filter === 'odd') return i % 2;
  if (scene.filter === 'others') return i % 2 && i !== scene.source;
  return true;
});
const receivers = () => visible().filter(i => scene.selected.has(i) && i !== scene.source);
const art = [portrait(false,false),portrait(false,true),portrait(true,false),portrait(true,true)];
const picture = id => art[Number(scene.wide)*2 + Number(id%4 > 1)];
const filter = (id, state = val(id)) => {
  const {ev=0,temp=0,tint=0,lights=0,shadows=0,skin=0,face=0,paper=2383,film='50D',raw=0,print=0} = state;
  const drift = (id*13%9-4)/100;
  return `brightness(${2**((ev+raw+print)/2) * (1+drift+(face+shadows)/460)}) contrast(${(paper===2393?1.17:1)-lights/420}) saturate(${1+skin/220+drift}) sepia(${.13+temp/800}) hue-rotate(${(film==='50D'?0:-12)+tint/7-temp/12+drift*140}deg)`;
};
const word = (id,cn,en,tip=false) => {
  const el = $(id), text = t(cn,en);
  if (!tip) el.textContent = text;
  el.setAttribute('aria-label',text);
  el.title = text;
};
const modal = $('modal'), content = modal.querySelector('article');
function openPanel(title, html) {
  $('title').textContent = title;
  content.innerHTML = html;
  if (!modal.open) modal.showModal();
}
function snapshot(key, value) {
  const i = scene.current;
  if (val(i)[key] === value) return;
  scene.history.push([i,val(i)]);
  scene.changes.set(i,{...val(i),[key]:value});
  if (i === scene.source) scene.targets = [];
  refresh();
}
function setPicture(node, id) {
  node.src = picture(id);
  node.classList.toggle('wide',scene.wide);
  node.style.filter = filter(id);
  node.dataset.frame = id;
}
function setMode(mode) {
  scene.mode = mode;
  // An example reference never selects a group or pins the source.
  if (scene.follow && !scene.source) {
    scene.reference = mode === 'B' ? (scene.current === 1 ? 2 : 1) : null;
  }
  refresh();
}
function layout() {
  const dual = scene.mode === 'B' && scene.reference && $('stage').clientWidth >= 940;
  const peek = !dual && scene.reference && scene.holding;
  $('refpane').hidden = !(dual || peek);
  $('livepane').hidden = !!peek;
  $('hold').hidden = !!dual || !scene.reference;
  $('stage').dataset.layout = dual ? 'dual' : 'hold';
  const ref = no(scene.reference), live = no(scene.current);
  word('reference', (dual ? '左图 · ' : '')+'参考 '+ref+' · 只读 ▾',
    (dual ? 'Left · ' : '')+'Ref '+ref+' · Read only ▾');
  word('active',dual ? '右图 · 编辑 '+live : '当前片 '+live,
    dual ? 'Right · Editing '+live : 'Editing '+live);
}
function display() {
  setPicture($('live'),scene.current);
  $('live').alt = t('当前片 ','Editing ') + no(scene.current);
  if (scene.reference) {
    setPicture($('ref'),scene.reference);
    $('ref').alt = t('只读参考 ','Read-only reference ') + no(scene.reference);
  }
  layout();
}
function thumb(id) {
  const picked = scene.selected.has(id);
  return `<div class="thumb"><button data-photo="${id}" class="${scene.current===id?'selected':''}" aria-label="${t('查看 ','View ')+no(id)}" aria-current="${id===scene.current}"><img alt="" src="${picture(id)}" style="filter:${filter(id)}"><span>${id===scene.source?'⚑ ':''}${no(id)}</span></button>
  <input aria-label="${t('勾选 ','Pick ')+no(id)}" data-pick="${id}" type="checkbox" ${picked?'checked':''}></div>`;
}
function strip() {
  const el = $('strip');
  const frames = visible();
  const before = document.activeElement?.dataset;
  const focus = before?.pick || before?.photo;
  el.innerHTML = frames.map(thumb).join('');
  if (focus && !modal.open) el.querySelector(`[data-${before.pick?'pick':'photo'}="${focus}"]`)?.focus({preventScroll:true});
  el.querySelector('.selected')?.scrollIntoView({block:'nearest',inline:'nearest'});
  $('count').innerHTML = `${frames.length} / 100<br>${t('已选','Picked')} ${scene.selected.size}`;
}
function refresh() {
  const i = scene.current;
  const {source,mode} = scene;
  word('single', 'A  单图', 'A  Single');
  word('compare', 'B  对照', 'B  Compare');
  $('single').classList.toggle('on',mode==='A');
  $('compare').classList.toggle('on',mode==='B');
  word('file',`晴日 / ${no(i)}`,`Daylight / ${no(i)}`);
  word('read','合成预览 · 仅本页','Synthetic · Preview only');
  word('library','图库','Library');
  word('edit','编辑','Edit');
  word('language','EN','中文');
  word('theme','切换明暗','Toggle theme',true);
  word('output','导出范围','Export scope');
  word('pin','⚑ 设为定调','⚑ Set source');
  word('source','定调 '+no(source),'Source '+no(source));
  word('follow',scene.follow?'跟随':'恢复跟随',scene.follow?'Linked':'Relink');
  $('follow').disabled = scene.follow;
  word('hold','按住 R 看参考','Hold R for ref');
  word('aspect',scene.wide?'横幅':'竖幅',scene.wide?'3∶2':'2∶3');
  word('backdrop','背景','Canvas');
  word('sync','预览风格  '+receivers().length,'Preview style  '+receivers().length);
  $('sync').disabled = !source || !receivers().length;
  word('trials','试片台','Film trials',true);
  word('portrait','人像','Portrait',true);
  word('history','撤销本页调整','Undo preview',true);
  $('history').disabled = !scene.history.length;
  word('help','帮助','Help',true);
  word('close','关闭','Close',true);
  word('grade','成片调整','Final print');
  const sc = val(i);
  word('recipe',`${t('试片','Try')}　${sc.film||'50D'}  +  ${sc.paper||2383}　›`,`Try　${sc.film||'50D'}  +  ${sc.paper||2383}　›`);
  word('select','选前 24 张','Pick first 24');
  const options = [['all','全部','All'],['group','修图组','Picks'],['odd','组内奇数','Odd picks'],['others','奇数去定调','Odd excl. source']];
  $('filter').innerHTML = options.map(([key,cn,en])=>`<option value="${key}">${t(cn,en)}</option>`).join('');
  $('filter').value = scene.filter;
  word('notice','示意直方图 · 不写文件','Illustrative histogram · No files written');
  strip();
  inputs();
  display();
}

const sliders = [
  ['ev','曝光 EV','Exposure EV',3,.05],['temp','色温偏移','Temperature',100,1],
  ['tint','色调','Tint',100,1],['lights','高光','Highlights',100,1],['shadows','阴影','Shadows',100,1],
  ['face','面部提亮','Face light',100,1],['skin','肤色浓度','Skin colour',100,1],
  ['raw','解码曝光','Decode EV',3,.05],['print','印放亮度','Print light',3,.05],
];
function inputMarkup([key,cn,en,max,step]) {
  const label = t(cn,en);
  const attrs = `min="-${max}" max="${max}" step="${step}"`;
  return `<div class="row"><button data-reset="${key}" title="${t('重置','Reset')}">${label}</button><input id="${key}N" aria-label="${label}" type="number" ${attrs}></div><input type="range" id="${key}" aria-label="${label}" ${attrs}>`;
}
function controls() {
  $('fields').innerHTML = sliders.slice(0,5).map(inputMarkup).join('');
  $('people').innerHTML = `<b>${t('人像','Portrait')}</b>`+sliders.slice(5,7).map(inputMarkup).join('');
  $('extra').innerHTML = [t('RAW 解码','RAW decode'),t('印放','Enlarger')].map((name,i)=>`<details><summary>${name}</summary>${inputMarkup(sliders[i+7])}</details>`).join('');
  for (const [key,,,max] of sliders) {
    const range = $(key), number = $(key+'N');
    range.oninput = () => {
      number.value = range.value;
      $('live').style.filter = filter(scene.current,{...val(scene.current),[key]:+range.value});
    };
    number.onchange = range.onchange = e => snapshot(key, Math.min(max, Math.max(-max,+e.target.value || 0)));
    range.ondblclick = () => snapshot(key,0);
    document.querySelector(`[data-reset="${key}"]`).onclick = () => snapshot(key,0);
  }
}
function inputs() {
  for (const [key] of sliders) $(key).value = $(key+'N').value = val(scene.current)[key] ?? 0;
}
function select(id) {
  if (!id) return;
  scene.current = id;
  refresh();
}
function setSource() {
  scene.source = scene.current;
  if (scene.follow) scene.reference = scene.source;
  scene.targets = [];
  refresh();
}
function setReference(id) {
  scene.reference = id;
  scene.follow = false;
  refresh();
}
function pick24() {
  if (scene.follow && !scene.source) scene.reference = null;
  scene.selected = new Set(all.slice(0,24));
  scene.targets = [];
  scene.filter = 'group';
  refresh();
}
function filterBy(key) {
  scene.filter = key;
  const frames = visible();
  scene.targets = scene.targets.filter(id => frames.includes(id));
  if (!frames.includes(scene.current) && frames.length) scene.current = frames[0];
  refresh();
}
function sheet() {
  openPanel(t('图库 · 100 张合成图','Library · 100 synthetic frames'),
    `<div class="buttons"><button id="first" class="primary">${t('选前 24 张','Pick first 24')}</button>
    <button id="clear">${t('清空勾选','Clear picks')}</button><small>${t('已勾选','Picked')} ${scene.selected.size}</small></div><div class="sheet">${all.map(thumb).join('')}</div>`);
  $('first').onclick = () => {pick24();modal.close()};
  $('clear').onclick = () => {scene.selected.clear();scene.targets=[];filterBy('all');sheet()};
}
function trial(tab='film') {
  const i = scene.current;
  const a = val(i);
  const b = scene.trial ??= {film:a.film||'50D',paper:a.paper||2383};
  const options = tab==='film' ? ['50D','250D'] : [2383,2393];
  openPanel(t('试片台 · 示意','Film trials · Simulation'),`
    <div class="grid">${[a,{...a,...b}].map((x,j)=>`<div><img alt="" src="${picture(i)}" style="filter:${filter(i,x)}">${j?'B':'A'}　${x.film||'50D'} + ${x.paper||2383}</div>`).join('')}</div>
    <div class="buttons"><button id="films" class="${tab==='film'?'on':''}">${t('比较胶片','Compare film')}</button>
    <button id="papers" class="${tab==='paper'?'on':''}">${t('锁片比相纸','Lock film')}</button>
    ${options.map(v=>`<button data-choose="${v}" class="${b[tab]===v?'on':''}">${v}</button>`).join('')}</div>
    <p>${t('只比较风格。这里不模拟实际胶片、颗粒或发丝细节。','Style sketch only. No film, grain or fine detail simulation.')}</p>
    <div class="buttons"><button id="apply" class="primary">${t('在本页试用','Try on this page')}</button><button id="cancel">${t('取消','Cancel')}</button></div>`);
  $('films').onclick = () => trial();
  $('papers').onclick = () => trial('paper');
  content.querySelectorAll('[data-choose]').forEach(el=>el.onclick=()=>{
    b[tab] = tab==='film'?el.dataset.choose:+el.dataset.choose;
    trial(tab);
    content.querySelector('.on[data-choose]').focus();
  });
  $('cancel').onclick = () => modal.close();
  $('apply').onclick = () => {
    if (b.film!==(a.film||'50D') || b.paper!==(a.paper||2383)) {
      scene.history.push([i,a]);
      scene.changes.set(i,{...a,...b});
      if(i===scene.source)scene.targets=[];
      refresh();
    }
    modal.close();
  };
}
