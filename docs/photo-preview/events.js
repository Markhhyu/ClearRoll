'use strict';

$('sync').onclick = () => {
  scene.targets = receivers();
  const id = scene.source, sc = val(id), n = scene.targets.length;
  const hidden = group().filter(i => i!==id && !scene.targets.includes(i));
  openPanel(t('仅同步风格 · 只读预览','Style only · Read-only preview'),`
    <div class="buttons"><img width="52" alt="" src="${picture(id)}" style="filter:${filter(id)}">
    <b>${t('定调片','Source')} ${no(id)}　·　${sc.film||'50D'} + ${sc.paper||2383}　→　${n} ${t('张','frames')}</b></div>
    <p>${t('仅预览片纸、曲线和 HSL。保留每张曝光、白平衡、印放校正、裁切及人像修饰。','Film, paper, curves and HSL only. Keep each exposure, WB, enlarger correction, crop and portrait retouch.')}</p>
    <b>${t('可见目标','Visible targets')}</b><p>${scene.targets.map(no).join(' · ')}</p>
    <b>${t('筛掉','Hidden')} ${hidden.length}</b><p>${hidden.map(no).join(' · ')}</p>
    <p>${t('来源为本页草稿。缺少逐张历史，需人工核对。未写入。','In-page draft. Review individual edits manually. Nothing written.')}</p>`);
};
$('output').onclick = () => {
  const n = scene.selected.size;
  const ranges = [[t('当前片','Current'),1],[t('上次预览目标','Previewed targets'),scene.targets.length],[t('整个修图组','All picks'),n]];
  openPanel(t('导出范围 · 预览','Export scope · Preview'),
    ranges.map(([name,count])=>`<p class="bar">${name}<b data-count="${count}">${count}</b></p>`).join('')+
    `<p>${t('仅核对张数。没有建立任务或输出文件。','Counts only. No jobs or output files.')}</p>`);
};
$('reference').onclick = () => {
  openPanel(t('固定只读参考图','Choose read-only reference'),
    `<div class="sheet">${[...new Set([scene.current,...group()])].map(i=>`<button class="thumb" data-ref="${i}"><img src="${picture(i)}" alt="${no(i)}" style="filter:${filter(i)}"><span>${no(i)}</span></button>`).join('')}</div>`);
  content.querySelectorAll('[data-ref]').forEach(button=>button.onclick=()=>{
    setReference(+button.dataset.ref);
    modal.close();
  });
};
$('library').onclick = sheet;
$('edit').onclick = () => $('ev').focus();
$('pin').onclick = setSource;
$('follow').onclick = () => {scene.follow=true;scene.reference=scene.source;refresh()};
$('select').onclick = pick24;
$('filter').onchange = e => filterBy(e.target.value);
$('trials').onclick = $('recipe').onclick = () => trial();
$('portrait').onclick = () => $('face').focus();
$('history').onclick = () => {
  const [i,old] = scene.history.pop();
  scene.changes.set(i,old);
  if(i===scene.source)scene.targets=[];
  refresh();
  word('notice','已撤销 '+no(i),'Undone '+no(i));
};
$('help').onclick = () => openPanel(t('晴日 · 人像工作区','Daylight · Portrait studio'),`
  <p>${t('勾选修图组，给当前片加图钉，再切换参考图。预览只列出可见且勾选的目标。','Pick frames, pin the source, then switch reference. Only visible picks enter the preview.')}</p>
  <p>← →　${t('换片','Browse')}　 P　${t('定调','Pin')}　 R　${t('按住参考','Hold reference')}　 Esc　${t('关闭','Close')}</p>
  <p>${t('点击参数名归零，方向键微调。插画和色彩均为示意，刷新即还原。','Click a label to reset. Arrow keys fine tune. Illustrations and colour are simulated. Reload to reset.')}</p>`);
$('single').onclick = () => {scene.mode='A';refresh()};
$('compare').onclick = () => {
  scene.mode='B';
  if (!scene.reference) scene.reference=scene.source||scene.current;
  refresh();
};
$('theme').onclick = () => document.body.classList.toggle('light');
$('language').onclick = () => {
  scene.english=!scene.english;
  document.documentElement.lang=scene.english?'en':'zh-CN';
  controls();
  refresh();
};
$('zoom').onchange = e => document.body.style.setProperty('--scale',parseInt(e.target.value,10)/100);
$('aspect').onclick = () => {scene.wide=!scene.wide;refresh()};
$('backdrop').onclick = () => {
  scene.canvas=(scene.canvas+1)%3;
  document.body.style.setProperty('--canvas',['#313234','#171819','#babcbe'][scene.canvas]);
};
$('close').onclick = () => modal.close();
modal.onclose = () => {scene.trial=null};
document.addEventListener('click',event=>{
  const target = event.target.closest('[data-photo]');
  if (!target) return;
  select(+target.dataset.photo);
  if (modal.open) modal.close();
});
document.addEventListener('change',event=>{
  const target=event.target;
  if(!target.dataset.pick)return;
  const id=+target.dataset.pick;
  if(target.checked)scene.selected.add(id);else scene.selected.delete(id);
  scene.targets=[];
  filterBy(scene.filter);
  if(modal.open)sheet();
});
function hold(active) {scene.holding=active;layout()}
$('hold').onpointerdown = e => {e.currentTarget.setPointerCapture(e.pointerId);hold(true)};
$('hold').onlostpointercapture = () => hold(false);
window.onblur = () => hold(false);
document.addEventListener('keydown',event=>{
  if(modal.open || event.ctrlKey || event.metaKey || event.altKey || event.target.matches('input,select,#divider'))return;
  const key=event.key.toLowerCase();
  if(key==='p')setSource();
  if(key==='r')hold(true);
  if(key==='arrowleft'||key==='arrowright'){
    const ids=visible();
    event.preventDefault();
    select(ids[ids.indexOf(scene.current)+(key==='arrowleft'?-1:1)]);
  }
});
document.addEventListener('keyup',e=>{if(e.key.toLowerCase()==='r')hold(false)});
const resize = px => document.body.style.setProperty('--side',Math.min(440,Math.max(270,px))+'px');
$('divider').onpointerdown = e => e.target.setPointerCapture(e.pointerId);
$('divider').onpointermove = e => {
  if(e.target.hasPointerCapture(e.pointerId))resize(innerWidth-e.clientX);
};
$('divider').onkeydown = e => {
  if (['ArrowLeft','ArrowRight'].includes(e.key)) resize(document.querySelector('aside').clientWidth+(e.key==='ArrowLeft'?10:-10));
};
new ResizeObserver(layout).observe($('stage'));
controls();
refresh();
