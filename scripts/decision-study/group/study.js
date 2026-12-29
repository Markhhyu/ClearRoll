'use strict';

const photos = ['A', 'B', 'C'];
const stocks = ['2383', '2393'];
const main = document.querySelector('main');
const actions = document.querySelector('#actions');
const hint = document.querySelector('#hint');
const summary = document.querySelector('#summary');
const tabs = [...document.querySelectorAll('header button')];
let mode, step, draft, phase, receipt;

function reset(name) {
  mode = name;
  step = 0;
  draft = {};
  receipt = null;
  phase = 'pick';
  draw();
}

function filename(id, stock) {
  return id.toLowerCase() + '-' + stock + '.jpg';
}

function valid(selection) {
  return Reflect.ownKeys(selection).length === photos.length &&
    photos.every(id => Object.hasOwn(selection, id) && stocks.includes(selection[id]));
}

function button(id, label, action, enabled = true) {
  const el = document.createElement('button');
  el.id = id;
  el.textContent = label;
  el.disabled = !enabled;
  el.onclick = () => { action(); draw(); };
  actions.append(el);
}

function sample(id, stock, label = '') {
  const el = document.createElement(label ? 'figure' : 'button');
  const img = document.createElement('img');
  img.src = filename(id, stock);
  img.alt = id + ' · ' + stock;
  el.append(img, label + img.alt);
  if (!label) {
    el.id = id + '-' + stock;
    el.className = 'sample';
    el.setAttribute('aria-pressed', String(draft[id] === stock));
    el.onclick = () => { draft[id] = stock; draw(); };
  }
  main.append(el);
}

function draw() {
  const row = receipt ?? draft;
  const all = valid(draft);
  const group = mode === 'group';
  const pinned = mode === 'pin' && step > 0;
  const choosing = phase === 'pick';
  main.replaceChildren();
  actions.replaceChildren();
  main.dataset.phase = phase;
  main.style.setProperty('--cols', choosing && !group && !pinned ? 2 : 3);
  main.style.setProperty('--height', choosing && group ? 'max(120px, 50vh - 150px)' : 'max(240px, 100vh - 250px)');
  tabs.forEach(tab => tab.setAttribute('aria-pressed', String(tab.id === mode)));
  summary.textContent = photos.map(id => id + ' · ' + (row[id] ?? '待选') +
    (row[id] && row.A && row[id] !== row.A ? '（例外）' : '')).join('　　');
  if (choosing) {
    hint.textContent = group ? '每列一张照片。点击试片选择印纸，上排 2383，下排 2393。' :
      '为照片 ' + photos[step] + ' 选择印纸。' + (pinned ? '左侧固定 A 的选择，仅供参考。' : '');
    if (pinned) sample('A', draft.A, '参考 · ');
    for (const stock of stocks) {
      for (const id of group ? photos : [photos[step]]) sample(id, stock);
    }
    if (!group && step) button('prev', '上一张', () => step--);
    if (!group && step < 2) button('next', '下一张', () => step++, !!draft[photos[step]]);
    else button('review', '核对清单', () => { phase = 'review'; }, all);
  } else {
    const reviewed = { ...row };
    hint.textContent = receipt ? '已确认 · 下方为本次清单回读' : '请逐张核对。与 A 选择不同的照片标为例外。';
    for (const id of photos) sample(id, row[id], row[id] === row.A ? '已选 · ' : '例外 · ');
    if (receipt) button('undo', '撤销确认', () => { receipt = null; phase = 'review'; });
    else {
      button('back', '返回修改', () => { phase = 'pick'; });
      button('confirm', '确认三张', () => {
        if (valid(draft) && photos.every(id => draft[id] === reviewed[id])) {
          receipt = Object.freeze({ ...draft });
          phase = 'done';
        } else {
          reset(mode);
        }
      }, all);
    }
  }
  if (!receipt) button('cancel', '取消并清空', () => reset(mode));
}

tabs.forEach(tab => { tab.disabled = true; });
Promise.all(photos.map(async id => {
  const pair = await Promise.all(stocks.map(async stock => {
    const image = new Image();
    image.src = filename(id, stock);
    await image.decode();
    return [image.naturalWidth, image.naturalHeight].join('x');
  }));
  if (pair[0] !== pair[1]) throw Error('size');
})).then(() => {
  tabs.forEach(tab => {
    tab.disabled = false;
    tab.onclick = () => { if (tab.id !== mode) reset(tab.id); };
  });
  reset('single');
}).catch(() => { hint.textContent = '无法试片。请检查六个 JPG 与每张照片两版的尺寸。'; });
