'use strict';
// P-22 layout study. All state is ephemeral. No product recipes or file handles.
const $ = id => document.getElementById(id);
const text = (zh, en) => document.documentElement.lang === 'en' ? en : zh;
const no = id => String(id).padStart(2, '0');
const pressed = (node, active) => node.setAttribute('aria-pressed', String(active));
const icons = {
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  sliders: 'M3 6h5m4 0h9M3 12h10m4 0h4M3 18h3m4 0h11M8 4h4v4H8zM13 10h4v4h-4zM6 16h4v4H6z',
  undo: 'M8 5l-5 5 5 5M3 10h11q7 0 7 8',
  redo: 'M16 5l5 5-5 5M21 10H10q-7 0-7 8',
  settings: 'M9 2h6l.7 3 2 1 3-.5 2 5-2.5 1.5v2l2 2-3 4-2.5-1-2 1-1 2h-4l-1-2-2-1-2.5 1-3-4 2-2v-2L1.3 10.5l2-5 3 .5 2-1zM16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
  export: 'M12 15V2M7 7l5-5 5 5M4 11v9h16v-9',
  flag: 'M5 22V3m0 1c6-5 8 5 15 0v10c-7 5-9-5-15 0',
  split: 'M12 2v20M9 5H3v14h6M15 5h6v14h-6M17 8v8',
  pair: 'M2 4h8v16H2zM14 4h8v16h-8z',
  zoom: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6M10 7v6M7 10h6',
  surround: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 3v18M15 5v14M18 7v10',
  expand: 'M4 10V4h6M14 4h6v6M20 14v6h-6M10 20H4v-6',
  pin: 'M8 3h8l-1 7 4 4H5l4-4zM12 14v8',
  film: 'M2 4h20v16H2zM7 4v16M17 4v16M2 9h5m-5 6h5M17 9h5m-5 6h5',
  left: 'M15 5l-7 7 7 7', right: 'M9 5l7 7-7 7', close: 'M6 6l12 12M18 6L6 18',
};
function translate() {
  for (const node of document.querySelectorAll('[data-en],[data-icon]')) {
    if (node.dataset.en) {
      node.dataset.zh ??= node.textContent;
      node.textContent = text(node.dataset.zh, node.dataset.en);
    }
    if (node.dataset.icon && !node.querySelector('svg')) {
      node.insertAdjacentHTML('afterbegin','<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round" stroke-linecap="round"><path d="' + icons[node.dataset.icon] + '"/></svg>');
    }
    if (node.dataset.tip) {
      node.title = node.dataset.tip;
      node.setAttribute('aria-label', node.title);
    }
  }
  $('before').title = $('before').textContent+' · Y';
  $('compare').title = $('compare').textContent;
}

const fields = {
  negative: ['底片曝光', 'Negative EV', -2, 2, .01, 0],
  temp: ['色温', 'Temperature', 2500, 8500, 1, 5500, '#7796e3,#bbbfc0,#edb860'],
  tint: ['色调', 'Tint', -100, 100, 1, 0, '#73bb94,#a8a9aa,#d783bf'],
  print: ['放相亮度', 'Print brightness', -2, 2, .01, 0],
  output: ['成片曝光', 'Output EV', -2, 2, .01, 0],
  contrast: ['对比度', 'Contrast', -100, 100, 1, 0],
  saturation: ['饱和度', 'Saturation', -100, 100, 1, 0, '#838487,#b28b69,#eea34a'],
  highlights: ['高光', 'Highlights', -100, 100, 1, 0],
  shadows: ['阴影', 'Shadows', -100, 100, 1, 0],
};
const sections = {
  basic: ['曝光与白平衡', 'Exposure and white balance', ['output','temp','tint']],
  process: ['冲印调整', 'Film and print exposure', ['negative','print'], '底片曝光控制受光，放相亮度单独调整印片。', 'Set film exposure and print brightness independently.'],
  finish: ['明暗与色彩', 'Tone and color', ['contrast','highlights','shadows','saturation']],
  tone: ['明暗层次', 'Tonal range', ['output','contrast','highlights','shadows']],
  color: ['色彩平衡', 'Color balance', ['temp','tint','saturation']],
};
const groups = { basic: ['basic','process','finish'], tone: ['tone','process'], color: ['color'] };
// Mock preview cues. No production film data or color matching.
const stocks = {
  '50D': '', '250D': 'contrast(.96) saturate(1.08) ',
  '200T': 'hue-rotate(6deg) saturate(.88) ', '500T': 'hue-rotate(-6deg) contrast(1.10) ',
};
const defaults = Object.fromEntries(Object.entries(fields).map(([key,f]) => [key,f[5]]));
// Each third of the triptych is shown as three framings. IDs are stable across filters.
const frames = Array.from({length:9}, (_,i) => ({
  id: i+1, panel: Math.floor(i/3), wide: [1,4,8].includes(i+1),
  factor: [1,1,1.45,1,1,1.4,1,1,1.35][i], picked: [2,5,7].includes(i+1),
  values: {...defaults, stock:'50D', paper:2383, ...(i===4 ? {temp:5700,negative:.15,contrast:6} : {})},
  undo: [], redo: [], detail: null,
}));
const frame = id => frames[id - 1];
const picked = () => frames.filter(f => f.picked);
const visible = () => $('filter').value === 'picked' ? picked() : frames;
let active = frame(5);
let reference = {...frame(7)};
let mode = 'edit', group = 'basic', view = 'single', candidate = null;
let deliveryGroup = false;
let pinned = false, lastTool = 'basic';
let drag = null;
const wide = matchMedia('(min-width: 1320px)');
const scroll = new Map();

// Material pickers share one state. Numeric inputs never leave the adjustment rail.
function positionTools() {
  const layout = $('layouts').value;
  const dock = layout==='A' || (layout==='C' && (pinned || (wide.matches && view==='single')));
  const parent = dock ? $('left') : $('inline');
  if ($('lab').parentElement!==parent) {
    const focused = document.activeElement.closest('#lab button,#pair button');
    parent.append($('lab'));
    (dock ? $('paperSlot') : $('compact')).append($('pair'));
    if (focused && !dock && !$('pair').contains(focused)) group = 'lab';
    if (dock && group==='lab') group = lastTool;
    if (focused) queueMicrotask(() => focused.focus());
  }
  const editing = mode==='edit';
  const proofing = mode==='trial' && dock;
  const infoParent = proofing ? $('left') : $('right');
  if ($('info').parentElement!==infoParent) {
    const focus = document.activeElement.closest('#info button');
    if (proofing) $('left').append($('info'));
    else $('locked').before($('info'));
    if (focus) queueMicrotask(() => focus.focus());
  }
  $('left').hidden = !dock || !(editing || proofing);
  $('tools').hidden = !editing && !proofing;
  $('tools').inert = !editing;
  $('locked').hidden = !proofing;
  $('lab').hidden = !editing;
  $('layouts').disabled = !editing;
  $('processTab').hidden = dock;
  $('controls').hidden = group==='lab';
  $('inline').hidden = group!=='lab';
  $('pin').hidden = layout!=='C' || !editing;
  pressed($('pin'),pinned);
  for (const button of $('tabs').children) pressed(button,button.dataset.group===group);
}
let dismissal;
function announce(message) {
  clearTimeout(dismissal);
  $('notice').textContent = message;
  dismissal = setTimeout(() => { $('notice').textContent = ''; },5000);
}

// Illustrative CSS effects only. These are not the film model or a soft proof.
function look(values) {
  if (!values) return 'none';
  const {negative,temp,tint,print,output,contrast,saturation,highlights,shadows,paper} = values;
  // Distinct visual cues only. Never use this CSS mock to judge real exposure or color.
  const lift = 2**(output/2) * (1 + (highlights + shadows)/500);
  const curve = (paper === 2393 ? 1.12 : 1) + (contrast + highlights/2 - shadows/2)/170;
  const warmth = (temp-5500)/3000;
  return stocks[values.stock]+'brightness('+2**(negative/2)+') contrast('+(1+negative*.07)+') '+
    'brightness('+2**(print/2)+') contrast('+curve+') brightness('+lift+') saturate('+(1+saturation/100)+') sepia('+
    Math.max(warmth,0)*.55+') hue-rotate('+(warmth*12 + tint/4)+'deg)';
}
function photo(f, values, zoom = false) {
  const detail = active.detail;
  const node = document.createElement('span');
  node.className = 'photo';
  node.dataset.frame = f.id;
  const ratio = f.wide || zoom ? 1.5 : 2/3;
  const factor = f.factor * (zoom ? 1.65 : 1);
  const size = factor * 3.015;
  const center = zoom ? .5 + (detail.x-.5)/f.factor : .5;
  const x = Math.max(.5/size, Math.min(1/3 - .5/size, center/3));
  node.style.setProperty('--x', ((f.panel/3 + x)*size - .5)/(size-1)*100+'%');
  node.style.setProperty('--y', (zoom ? detail.y : .42)*100+'%');
  node.style.setProperty('--aspect',ratio);
  node.style.setProperty('--factor',factor);
  node.style.filter = look(values);
  return node;
}

function refreshEdits() {
  // Keep pointer targets alive when leaving a number field by clicking a photo.
  const style = look(active.values);
  for (const photo of document.querySelectorAll('#stage [data-live] .photo,#frames [aria-current=true] .photo')) {
    photo.style.filter = style;
  }
  $('undo').disabled = mode!=='edit' || !active.undo.length;
  $('redo').disabled = mode!=='edit' || !active.redo.length;
  $('stockName').textContent = 'VISION3 '+active.values.stock;
  $('print').textContent = 'Kodak '+active.values.paper+text(' 印片',' print');
  for (const button of $('stocks').children) pressed(button,button.dataset.stock===active.values.stock);
  if (mode==='edit') showProofs();
  for (const row of document.querySelectorAll('.param')) row.refresh();
}
function commit(key, value) {
  if (active.values[key] === value) return;
  active.undo.push(active.values);
  active.redo = [];
  active.values = {...active.values, [key]: value};
  refreshEdits();
}
function historyStep(from, to) {
  if (mode !== 'edit' || !active[from].length) return;
  active[to].push(active.values);
  active.values = active[from].pop();
  refreshEdits();
}
function controls() {
  const container = $('controls');
  container.replaceChildren();
  for (const section of groups[lastTool]) {
    const [zh,en,keys,hintZh,hintEn] = sections[section];
    const box = document.createElement('fieldset');
    box.innerHTML = '<h2>'+text(zh,en)+'</h2>';
    if (hintZh) {
      const hint = document.createElement('small');
      hint.textContent = text(hintZh,hintEn);
      box.append(hint);
    }
    for (const key of keys) {
      const [cn,eng,min,max,step,initial,ramp] = fields[key];
      const label = text(cn,eng);
      const name = label + (key==='temp' ? ' · K' : step < 1 && !label.endsWith('EV') ? ' · EV' : '');
      const row = document.createElement('div');
      row.className = 'param';
      row.dataset.key = key;
      row.innerHTML = '<label></label><button type="button">↺</button><input type="number"><input type="range"><small role="alert"></small>';
      const [caption,reset,num,range,warning] = row.children;
      caption.textContent = name;
      caption.htmlFor = num.id = 'value-'+key;
      warning.id = 'error-'+key;
      num.setAttribute('aria-describedby',warning.id);
      reset.title = text('恢复默认值','Reset');
      reset.onclick = () => commit(key,initial);
      for (const input of [num,range]) {
        Object.assign(input,{min,max,step});
        input.setAttribute('aria-label', name);
      }
      if (ramp) range.style.setProperty('--ramp','linear-gradient(to right,'+ramp+')');
      function clearError() {
        warning.textContent = '';
        num.removeAttribute('aria-invalid');
      }
      const show = value => {
        clearError();
        num.value = value.toFixed(step < 1 ? 2 : 0);
        range.value = value;
        row.classList.toggle('changed',value!==initial);
        reset.disabled = value===initial;
        reset.setAttribute('aria-label',name+(value!==initial ? text('，已改，点击复位',', modified, reset') : text('，复位',', reset')));
      };
      row.refresh = () => show(active.values[key]);
      range.onpointerdown = e => {
        if (e.button!==0 || !e.isPrimary || drag) { e.preventDefault(); return; }
        drag = {owner:active,range,id:e.pointerId,canceled:false};
        range.setPointerCapture(e.pointerId);
      };
      range.oninput = () => {
        if (drag && (drag.canceled || drag.owner!==active)) { row.refresh(); return; }
        show(range.valueAsNumber);
        for (const node of $('stage').querySelectorAll('[data-live] .photo')) {
          node.style.filter = look({...active.values, [key]:range.valueAsNumber});
        }
      };
      range.onchange = () => { if (!drag) commit(key,range.valueAsNumber); };
      range.onpointerup = range.onpointercancel = range.onlostpointercapture = e => {
        if (drag?.id!==e.pointerId || drag.range!==range) return;
        const accept = e.type==='pointerup' && drag.owner===active && !drag.canceled;
        drag = null;
        if (accept) commit(key,range.valueAsNumber);
        else refreshEdits();
        positionTools();
      };
      function validate() {
        if (num.value && num.validity.valid) return true;
        num.setAttribute('aria-invalid','true');
        warning.textContent = text('请输入 '+min+' 至 '+max+'，步长 '+step+'。Esc 取消。',
          'Enter '+min+' to '+max+' in steps of '+step+'. Esc cancels.');
        return false;
      }
      num.oninput = clearError;
      num.onblur = () => {
        if (validate()) commit(key,num.valueAsNumber);
        else announce(text(name+' 未更新。',name+' unchanged. ')+warning.textContent);
        row.refresh();
      };
      num.onkeydown = e => {
        if (e.key === 'Escape') row.refresh();
        if (e.key === 'Escape' || (e.key==='Enter' && validate())) num.blur();
      };
      box.append(row);
    }
    container.append(box);
  }
}
function thumb(f, grid) {
  const node = document.createElement('button');
  node.className = 'thumb';
  node.dataset.id = f.id;
  node.setAttribute('aria-current', String(f===active));
  const status = f.picked ? text('已入选','Picked') : text('未入选','Not picked');
  const role = [];
  if (f.id===Number($('source').value)) role.push(text('定调','Style'));
  if (f.id===reference.id) role.push(text('参考','Ref'));
  node.setAttribute('aria-label', [no(f.id),status,...role].join(' · '));
  node.append(photo(f,f.values));
  if (role.length) node.insertAdjacentHTML('beforeend','<strong class="role">'+role.join('/')+'</strong>');
  node.insertAdjacentHTML('beforeend','<em>'+no(f.id)+'</em>'+(f.picked?'<strong>✓</strong>':''));
  node.onclick = () => select(f,grid);
  return node;
}
function select(f,fromGrid=false) {
  if (mode==='delivery' || mode==='trial') return;
  if (mode==='library' && fromGrid && active===f) { navigate('edit'); return; }
  active = f;
  render();
}
function step(by, origin=active) {
  const list = visible();
  const f = list[list.indexOf(origin)+by] ?? origin;
  if (f!==active) select(f);
  else if (origin!==active) render();
  if (mode==='library') $('stage').querySelector('[aria-current=true]').focus();
}
function mark(pick) {
  if (!['library','edit'].includes(mode)) return;
  const index = visible().indexOf(active);
  active.picked = pick;
  if (!visible().length) {
    $('filter').value = 'all';
    announce(text('入选已清空，已显示全部照片。','No picks left. Showing all photos.'));
  }
  if (!visible().includes(active)) select(visible()[index] ?? visible().at(-1));
  else render();
}
let proofReturn;
function navigate(next, paper=active.values.paper, trigger=document.activeElement) {
  const returning = mode==='trial' && next==='edit';
  if (next==='trial') proofReturn = trigger;
  mode = next;
  candidate = next==='trial' ? paper : null;
  if (next==='delivery') deliveryGroup = false;
  document.body.classList.remove('focus');
  pressed($('focus'),false);
  $('info').scrollTop = 0;
  render();
  if (next==='trial') $('paper'+candidate).focus();
  if (returning) {
    if (proofReturn?.isConnected && proofReturn!==document.body && proofReturn.getClientRects().length) {
      proofReturn.focus();
    } else $('try').focus();
  }
  if (next!=='trial') proofReturn = null;
}
function toggleView(which) {
  if (mode!=='edit') return;
  view = view===which ? 'single' : which;
  render();
}
function zoom(x=.5,y=.42) {
  active.detail = active.detail ? null : {x,y};
  drawStage();
}

function drawStage() {
  const detail = active.detail;
  const stage = $('stage');
  const keep = document.activeElement.closest('#stage button');
  const index = Array.from(stage.querySelectorAll('button')).indexOf(keep);
  stage.replaceChildren();
  pressed($('zoom'), !!detail);
  if (mode==='library') {
    for (const f of visible()) stage.append(thumb(f,true));
  } else {
    function pane(f, values, label, live=false) {
      const p = document.createElement('div');
      p.className = 'pane';
      if (live) p.dataset.live = '';
      const mount = document.createElement('div');
      mount.className = detail ? 'mount detail' : 'mount';
      const img = document.createElement('button');
      const sample = photo(f,values,!!detail);
      img.className = 'photo';
      img.style.cssText = sample.style.cssText;
      img.dataset.frame = f.id;
      img.setAttribute('aria-label',(label||no(f.id)) + (detail ? text(' · 适合窗口',' · Fit') : text(' · 放大',' · Zoom')));
      img.onclick = e => {
        const rect = img.getBoundingClientRect();
        if (e.detail) zoom((e.clientX-rect.left)/rect.width,(e.clientY-rect.top)/rect.height);
        else zoom();
      };
      mount.append(img);
      p.append(mount);
      if (label) {
        const caption = document.createElement('small');
        caption.textContent = label;
        p.append(caption);
      }
      stage.append(p);
    }
    if (mode==='trial') {
      for (const paper of [2383,2393]) pane(active,{...active.values,paper},active.values.stock+'  /  '+paper);
    } else if (mode==='delivery') {
      pane(active,active.values,text('当前示意图','Current preview')+' · '+no(active.id));
    } else {
      if (view==='reference') pane(reference,reference.values,text('只读参考','Reference')+' · '+no(reference.id));
      if (view==='before') pane(active,null,text('调整前','Before'));
      pane(active,active.values,view==='single' ? '' : text('当前','Current')+' · '+no(active.id),true);
    }
  }
  if (keep) {
    const buttons = stage.querySelectorAll('button');
    (stage.querySelector('[aria-current=true]') || buttons[index] || buttons[0])?.focus({preventScroll:true});
  }
}

function showInfo() {
  const info = $('info');
  const old = document.activeElement.closest('#info button')?.id;
  info.replaceChildren();
  const add = (tag, content, parent=info) => {
    const el = document.createElement(tag);
    el.textContent = content;
    parent.append(el);
    return el;
  };
  const option = (id, label, on, click) => {
    const button = add('button', (on ? '✓　' : '') + label);
    button.id = id;
    pressed(button,on);
    button.onclick = click;
  };
  if (mode==='library') {
    add('h2',text('本组入选','Picked')+' · '+picked().length+' / '+frames.length);
    add('p',picked().map(f=>no(f.id)).join('　') || text('尚未入选','None picked'));
    add('p',text('点缩略图定位，再点一次或按回车修图。按 P 入选，按 U 取消。','Click to select. Click again or press Enter to edit. P picks, U unpicks.'));
    const toggle = add('button', (active.picked ? text('取消入选','Unpick') : text('入选','Pick'))+' · '+no(active.id));
    toggle.id = 'toggle';
    toggle.onclick = () => mark(!active.picked);
    const open = add('button',text('修这张','Edit')+' · '+no(active.id));
    open.className = 'primary';
    open.onclick = () => navigate('edit');
  } else if (mode==='trial') {
    add('h2',text('单张试印','Proof')+' · '+no(active.id)+'   /   '+active.values.stock);
    add('p',text('点击任一张可同时放大。仅替换当前片的印片，保留各项曝光和白平衡。','Click either photo to inspect both. Only the print stock changes. Exposure and white balance stay put.'));
    for (const paper of [2383,2393]) {
      option('paper'+paper,'Kodak '+paper+(paper===active.values.paper ? text(' · 当前',' · Current') : ''),
        candidate===paper, () => { candidate=paper; showInfo(); });
    }
    const actions = add('footer','');
    add('button',text('取消','Cancel'),actions).onclick = () => navigate('edit');
    const accept = add('button',text('仅用在 ','Apply to ')+no(active.id),actions);
    accept.id = 'applyPaper';
    accept.className = 'primary';
    accept.disabled = candidate===active.values.paper;
    accept.onclick = () => {
      const paper = candidate;
      navigate('edit');
      commit('paper',paper);
    };
    add('small',text('← → 选择印片　回车采用　Esc 取消','← → Select print　Enter Apply　Esc Cancel')).className = 'keys';
  } else if (mode==='delivery') {
    add('h2',text('核对交付范围','Review delivery'));
    const list = deliveryGroup ? picked() : [active];
    if (!list.includes(active)) {
      add('p',text('画布中的 '+no(active.id)+' 不在交付清单内。','Photo '+no(active.id)+' is outside the delivery list.')).className='warning';
    } else {
      add('p',text('画布只显示当前片。请核对下方清单。','Only the current photo is shown. Check the list below.'));
    }
    option('one',text('当前照片','Current')+' · '+no(active.id),!deliveryGroup,()=>{ deliveryGroup=false; showInfo(); });
    option('many',text('全部入选','All picks')+' · '+picked().length,deliveryGroup,()=>{ deliveryGroup=true; showInfo(); });
    $('many').disabled = !picked().length;
    for (const f of list) {
      const row = add('div','');
      row.className = 'manifest';
      const img = add('div','',row);
      img.className = 'mount';
      img.append(photo(f,f.values));
      add('span',no(f.id)+'　'+f.values.stock+' / '+f.values.paper+'　'+text('成片','Output')+' '+f.values.output.toFixed(2)+' EV',row);
    }
    add('p',text('演示到此为止，不写文件。','Preview only. No files will be written.'));
    add('button',text('返回修图','Back to editing')).onclick = () => navigate('edit');
  }
  if (old) $(old)?.focus({preventScroll:true});
}
function showProofs() {
  for (const paper of [2383,2393]) {
    let button = $('proof'+paper);
    if (!button) {
      button = document.createElement('button');
      button.id = 'proof'+paper;
      button.onclick = () => navigate('trial',paper,button);
      button.innerHTML = '<span class="mount"></span><span></span>';
      $('proofs').append(button);
    }
    const current = paper===active.values.paper;
    button.firstChild.replaceChildren(photo(active,{...active.values,paper}));
    button.lastChild.textContent = (current ? '✓ ' : '') + paper;
    button.setAttribute('aria-label',text('试印 ','Proof ')+paper+(current ? text(' · 当前',' · Current') : ''));
    button.setAttribute('aria-current',String(current));
  }
}
function render() {
  const editing = mode==='edit', locked = mode==='trial' || mode==='delivery';
  $('hold').hidden = !editing || view!=='reference';
  $('stage').classList.remove('peek');
  document.body.dataset.mode = mode;
  positionTools();
  $('info').hidden = editing;
  $('name').textContent = 'DSC_00'+no(active.id)+'.ARW';
  pressed($('library'),mode==='library');
  pressed($('edit'),editing || mode==='trial');
  pressed($('pick'),active.picked);
  pressed($('before'),view==='before');
  pressed($('compare'),view==='reference');
  for (const id of ['before','compare','focus']) $(id).hidden = !editing;
  $('zoom').hidden = mode==='library';
  $('deliver').disabled = locked;
  for (const id of ['filter','pick','source','ref']) $(id).disabled = locked;
  $('filter').options[0].textContent = text('全部','All')+' · '+frames.length;
  $('filter').options[1].textContent = text('入选','Picks')+' · '+picked().length;
  $('filter').options[1].disabled = !picked().length;
  const list = visible();
  $('previous').disabled = locked || list[0]===active;
  $('next').disabled = locked || list.at(-1)===active;
  const stripFocused = $('frames').contains(document.activeElement);
  $('frames').replaceChildren(...list.map(f => {
    const node = thumb(f,false);
    node.disabled = locked;
    return node;
  }));
  const current = $('frames').querySelector('[aria-current=true]');
  if (stripFocused) current.focus({preventScroll:true});
  current.scrollIntoView({block:'nearest',inline:'nearest'});
  if (!editing) showInfo();
  drawStage();
  refreshEdits();
}

for (const stock of Object.keys(stocks)) {
  const button = document.createElement('button');
  button.dataset.stock = stock;
  button.innerHTML = '<strong aria-hidden="true">'+stock+'</strong><span>Kodak<small>VISION3 '+stock+'</small></span>';
  button.onclick = () => commit('stock',stock);
  $('stocks').append(button);
}
for (const id of ['source','ref']) {
  for (const f of frames) $(id).add(new Option(no(f.id),f.id));
}
$('source').value = '2';
$('ref').value = '7';
$('source').onchange = render;
$('ref').onchange = () => {
  reference = {...frame(Number($('ref').value))};
  if (mode==='edit') view='reference';
  render();
};
$('filter').add(new Option('', 'all'));
$('filter').add(new Option('', 'picked'));
$('filter').onchange = () => { if (!visible().includes(active)) select(visible()[0]); else render(); };
$('pick').onclick = () => mark(!active.picked);
$('library').onclick = () => navigate('library');
$('edit').onclick = () => navigate('edit');
$('try').onclick = () => navigate('trial',active.values.paper,$('try'));
$('deliver').onclick = () => navigate('delivery');
$('settings').onclick = () => $('prefs').showModal();
$('light').onchange = e => document.documentElement.classList.toggle('light', e.target.checked);
$('gray').onclick = () => pressed($('gray'),$('stage').classList.toggle('gray'));
function changeLayout() {
  positionTools();
  $('frames').querySelector('[aria-current=true]').scrollIntoView({block:'nearest',inline:'nearest'});
}
$('layouts').onchange = changeLayout;
$('pin').onclick = () => { pinned = !pinned; changeLayout(); };
wide.onchange = () => { if (!drag) changeLayout(); };
$('scale').onchange = e => document.documentElement.style.setProperty('--unit',parseInt(e.target.value,10)/100);
$('language').onchange = e => {
  document.documentElement.lang = e.target.value;
  translate();
  controls();
  render();
};
$('undo').onclick = () => historyStep('undo','redo');
$('redo').onclick = () => historyStep('redo','undo');
$('previous').onclick = () => step(-1);
$('next').onclick = () => step(1);
$('before').onclick = () => toggleView('before');
$('compare').onclick = () => toggleView('reference');
$('hold').onpointerdown = e => {
  $('hold').setPointerCapture(e.pointerId);
  $('stage').classList.add('peek');
};
$('hold').onkeydown = e => {
  if (e.key===' ' || e.key==='Enter') {
    e.preventDefault();
    $('stage').classList.add('peek');
  }
};
function releasePeek() { $('stage').classList.remove('peek'); }
$('hold').onlostpointercapture = $('hold').onblur = releasePeek;
function cancelDrag() {
  if (!drag) return;
  drag.canceled = true;
  refreshEdits();
}
window.onblur = () => { releasePeek(); cancelDrag(); };
$('hold').onkeyup = e => { if (e.key===' ' || e.key==='Enter') releasePeek(); };
$('zoom').onclick = () => zoom();
let focusReturn;
$('focus').onclick = () => {
  const enabled = document.body.classList.toggle('focus');
  pressed($('focus'),enabled);
  if (enabled) {
    focusReturn = document.activeElement;
    $('focus').focus();
  } else {
    if (focusReturn?.isConnected && focusReturn.getClientRects().length) focusReturn.focus();
    else $('focus').focus();
    focusReturn = null;
  }
};
for (const button of $('tabs').children) button.onclick = () => {
  scroll.set(group,$('tools').scrollTop);
  group = button.dataset.group;
  if (group!=='lab' && group!==lastTool) {
    lastTool = group;
    controls();
  }
  render();
  $('tools').scrollTop = scroll.get(group) || 0;
};
document.addEventListener('pointerdown', e => {
  if (drag && e.pointerId!==drag.id) e.preventDefault();
},true);
document.addEventListener('keydown', e => {
  // A held slider owns one photo until release, including when the filter could advance.
  if (drag) {
    if (e.key==='Escape') cancelDrag();
    e.preventDefault();
    return;
  }
  if ($('prefs').open || e.isComposing || e.altKey || e.target.closest('input:not([type=range]),select,[contenteditable]')) return;
  const key = e.key.toLowerCase();
  if (e.target.matches('input[type=range]') && key.startsWith('arrow')) return;
  const target = e.target.closest('.thumb');
  const origin = target ? frame(Number(target.dataset.id)) : active;
  if (e.ctrlKey || e.metaKey) {
    if (key==='z') (e.shiftKey ? $('redo') : $('undo')).click();
    else if (key==='b' && mode==='edit') $('focus').click();
    else return;
  } else if (key==='t' && mode==='edit' && origin===active) {
    if (!e.repeat) navigate('trial');
  } else if (mode==='trial' && (key==='arrowleft' || key==='arrowright')) {
    candidate = key==='arrowleft' ? 2383 : 2393;
    showInfo();
    $('paper'+candidate).focus();
  } else if (mode==='trial' && key==='enter' && e.target===$('paper'+candidate)) {
    if (!e.repeat) $('applyPaper').click();
  } else if (key==='arrowleft') step(-1,origin);
  else if (key==='arrowright') step(1,origin);
  else if (key==='p' || key==='u') {
    if (!e.repeat) {
      active = origin;
      mark(key==='p');
    }
  }
  else if (key==='y') toggleView('before');
  else if (key==='escape') {
    if (document.body.classList.contains('focus')) $('focus').click();
    else if (mode!=='edit') navigate('edit');
    else if (active.detail) zoom();
    else if (view!=='single') toggleView(view);
  } else if (key==='enter' && mode==='library' && !e.target.closest('button:not(.thumb)')) {
    active = origin;
    navigate('edit');
  }
  else return;
  e.preventDefault();
});
translate();
controls();
render();
