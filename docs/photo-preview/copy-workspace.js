'use strict';
// An isolated, one-time copy. Browsing, zooming and changing the selection never edit the roll.
function installCopy() {
  const dialog=$('copyDialog');
  const copyFields=['stock','paper','grain','contrast','saturation','highlights','shadows','temp','tint','output','negative','print'];
  const defaults=new Set(['stock','paper','grain']);
  function fieldValue(key,value) {
    if (key==='stock'||key==='paper') return String(value);
    return value.toFixed(fields[key][4]<1?2:0)+(fields[key][6]?' '+fields[key][6]:'');
  }

  dialog.innerHTML=`
    <div class="copyTop line">
      <h2 id="copyTitle"></h2>
      <span id="copyCount" role="status"></span>
      <button id="cancelCopy" autofocus></button>
    </div>
    <div class="copySource">
      <h3 id="copySourceTitle"></h3>
      <button id="copyLatest"></button>
      <button id="copyPinned"></button>
      <div id="copyFrom"></div>
      <small id="copyMessage" role="status"></small>
    </div>
    <div class="copyCenter">
      <div class="copyBar line">
        <b id="copyFile"></b>
        <div class="end">
          <button id="copyMinus"></button>
          <button id="copyFit"></button>
          <button id="copyPlus"></button>
        </div>
      </div>
      <div id="copyPreview"></div>
      <div class="copyBar line">
        <span id="copyHint"></span>
        <div class="end">
          <div id="copyBrowse" role="group">
            <button id="copyAll"></button>
            <button id="copyChecked"></button>
          </div>
          <button id="copyPrev"></button>
          <button id="copyNext"></button>
        </div>
      </div>
    </div>
    <div class="copyRail">
      <div id="chooseCopy">
        <h3 id="copyOptionTitle"></h3>
        <div id="options"></div>
        <label class="copyOverride"><input type="checkbox" id="override"><span></span></label>
      </div>
      <div id="reviewCopy">
        <div id="copyCommon"></div>
        <h3 id="copyReviewTitle"></h3>
        <div id="changes"></div>
        <small id="copyOnce"></small>
      </div>
    </div>
    <div class="copyBottom">
      <div id="copySelect">
        <button id="pickTargets"></button>
        <button id="clearTargets"></button>
      </div>
      <span id="copySelected"></span>
      <div id="targets"></div>
      <div class="line copySubmit">
        <button id="changeCopy"></button>
        <button id="checkCopy" class="primary"></button>
        <button id="applyCopy" class="primary"></button>
      </div>
    </div>`;

  const scope=inspector(scale=>{
    $('copyFit').textContent=scale===1?tr('适合','Fit'):+scale.toFixed(2)+'×';
    $('copyMinus').disabled=scale===1;
    $('copyPlus').disabled=scale===8;
  });
  let source, targets, focused, pending, review, checkedOnly;
  const cameras=new Map();
  const sourceFrame=()=>source===ref?ref.source:source;
  const checked=id=>Array.from($(id).querySelectorAll('input:checked'),n=>n.value);
  const targetId=f=>'copyTarget'+f.id;
  const selected=()=>targets.filter(f=>$(targetId(f)).checked);

  function translateCopy() {
    $('cancelCopy').textContent=tr('取消','Cancel')+'　Esc';
    $('pickTargets').textContent=tr('勾选入选片','Use picks');
    $('clearTargets').textContent=tr('清空勾选','Clear');
    $('copySourceTitle').textContent=tr('同步来源','Copy from');
    $('copyBrowse').setAttribute('aria-label',tr('左右键浏览范围','Arrow key scope'));
    $('copyAll').textContent=tr('浏览全部','Browse all');
    $('copyChecked').textContent=tr('只看勾选','Checked only');
    $('copyOptionTitle').textContent=tr('同步项目','Fields to copy');
    $('override').nextElementSibling.textContent=tr('允许覆盖勾选项目中的手改','Replace manual edits in checked fields');
    $('copyReviewTitle').textContent=tr('逐张核对','Changes by photo');
    $('copyOnce').textContent=tr('仅执行一次，未列出的项目保持原值。','One-time copy. Other fields stay unchanged.');
    $('changeCopy').textContent=tr('返回选择','Back');
    $('checkCopy').textContent=tr('预览改动','Review changes');
    for (const [id,key,label] of [
      ['copyMinus','minus',tr('缩小','Zoom out')],['copyPlus','plus',tr('放大','Zoom in')],
      ['copyPrev','left',tr('上一张','Previous')+' · ←'],['copyNext','right',tr('下一张','Next')+' · →'],
    ]) {
      $(id).innerHTML=icon(key);
      $(id).title=label;
      $(id).setAttribute('aria-label',label);
    }
    $('copyFit').title=tr('适合窗口','Fit to window')+' · 0';
  }

  function checkbox(parent,value,name,on) {
    const box=add(parent,'input');
    box.type='checkbox';
    box.value=value;
    box.checked=on;
    box.setAttribute('aria-label',name);
    return box;
  }

  function chooseSource(next,requireChoice=false) {
    const previous=sourceFrame();
    if (source!==next) $('override').checked=false;
    source=next;
    pending=requireChoice;
    pressed($('copyLatest'),!pending && source===stylePhoto);
    pressed($('copyPinned'),!pending && source===ref);
    const different=ref.source===stylePhoto && changedRef();
    const keys=different?copyFields.filter(key=>ref.values[key]!==stylePhoto.values[key]):[];
    for (const [id,title,frame] of [['copyLatest',tr('最新定调','Latest style'),stylePhoto],
      ['copyPinned',tr('固定参考','Pinned reference'),ref]]) {
      const option=$(id);
      option.replaceChildren();
      const label=add(option,'span',title+' · '+num(frame.id));
      const material=keys.filter(key=>key==='stock'||key==='paper').map(k=>frame.values[k]).join(' / ');
      const values=keys.filter(key=>key!=='stock'&&key!=='paper').map(k=>fieldName(k)+' '+fieldValue(k,frame.values[k]));
      if (material) values.unshift(material);
      option.title=values.join(' · ');
      if (values.length) add(label,'small',values[0]+(values.length>1?'  +'+(values.length-1):''));
    }
    $('copyFrom').replaceChildren();
    photo(add($('copyFrom'),'div','','copySample'),source);
    add($('copyFrom'),'b',(pending?tr('待选 · ','Choose · '):'')+num(source.id)+'　'+source.values.stock+' / '+source.values.paper);
    $('copyMessage').classList.toggle('warning',different);
    $('copyMessage').textContent=different
      ? tr('同一张照片的两个版本不同。','The two versions differ. ')+(pending?tr('请先选择来源。','Choose one to continue.'):'')
      : tr('来源照片不会更改。','The source stays unchanged.');
    if (previous!==sourceFrame()) {
      // Never convert a previous source into a target or transfer permission to overwrite edits.
      checkedOnly=false;
      targets=list().filter(f=>f!==sourceFrame());
      focused=targets.includes(current)?current:targets[0];
      makeStrip();
    }
    for (const row of $('options').children) {
      const key=row.firstChild.value;
      row.lastChild.textContent=fieldValue(key,source.values[key]);
    }
    if (dialog.open) refresh();
  }

  function makeStrip() {
    $('targets').replaceChildren();
    for (const f of targets) {
      const tile=add($('targets'),'div','','copyTile');
      const button=add(tile,'button');
      button.dataset.id=f.id;
      button.setAttribute('aria-label',tr('查看 ','Inspect ')+num(f.id)+(f.picked?tr(' · 入选',' · Picked'):''));
      photo(button,f);
      if (f.picked) button.insertAdjacentHTML('beforeend',icon('flag'));
      button.onclick=()=>inspect(f);
      const label=add(tile,'label');
      const box=checkbox(label,f.id,tr('同步到 ','Copy to ')+num(f.id),false);
      box.id=targetId(f);
      add(label,'span',num(f.id));
      box.onchange=()=>{
        focused=f;
        if (box.checked && selected().length===1) checkedOnly=true;
        refresh();
      };
    }
    $('pickTargets').disabled=!targets.some(f=>f.picked);
  }

  // The preview and final change set share exactly the same field-level decision.
  function plan(frame) {
    const values={...frame.values}, manual=new Set(frame.manual),diff=[],skipped=[];
    for (const key of checked('options')) {
      const old=values[key],next=source.values[key];
      if (old===next) continue;
      if (manual.has(key) && !$('override').checked) {
        skipped.push(key);
        continue;
      }
      diff.push(key);
      values[key]=next;
      manual.delete(key);
    }
    return {frame,diff,skipped,change:changeFrame(frame,{values,manual})};
  }

  function refresh() {
    const chosen=selected(),keys=checked('options');
    if (!chosen.length) checkedOnly=false;
    pressed($('copyChecked'),checkedOnly);
    pressed($('copyAll'),!checkedOnly);
    $('copyAll').disabled=!targets.length;
    $('copyChecked').disabled=!chosen.length;
    $('clearTargets').disabled=!chosen.length;
    $('checkCopy').disabled=pending || !chosen.length || !keys.length;
    $('copyCount').textContent=targets.length
      ? chosen.length+tr(' 张 · ',chosen.length===1?' photo · ':' photos · ')+keys.length+tr(' 项',keys.length===1?' field':' fields')
      : tr('当前筛选没有其他照片，可切到「全部」。','No other photos here. Try All.');
    inspect(focused);
  }

  // The strip remains visible for inspection. After looking at an unchecked frame,
  // resume at the nearest eligible frame in the requested direction, without wrapping.
  function neighbor(by) {
    for (let i=targets.indexOf(focused)+by; i>=0 && i<targets.length; i+=by) {
      const f=targets[i];
      if ((!review && !checkedOnly) || $(targetId(f)).checked) return f;
    }
  }

  function browse(by) {
    const next=neighbor(by);
    if (!next) return;
    inspect(next);
    $('targets').querySelector('[aria-current=true]').focus();
  }

  function inspect(f) {
    focused=f;
    const area=$('copyPreview');
    scope.clear();
    area.replaceChildren();
    $('copyPrev').disabled=!neighbor(-1);
    $('copyNext').disabled=!neighbor(1);
    $('copyFile').textContent=f?filename(f):'';
    for (const id of ['copyMinus','copyFit','copyPlus']) $(id).hidden=!f;
    if (!f) {
      $('copyHint').textContent='';
      add(area,'span',$('copyCount').textContent);
      return;
    }
    const item=review?review.find(item=>item.frame===f):plan(f);
    for (const button of $('targets').querySelectorAll('button')) {
      const active=Number(button.dataset.id)===f.id;
      button.setAttribute('aria-current',String(active));
      if (active) button.scrollIntoView({block:'nearest',inline:'nearest'});
    }
    for (const row of $('changes').children) {
      const active=Number(row.dataset.id)===f.id;
      row.setAttribute('aria-current',String(active));
      if (active) row.scrollIntoView({block:'nearest'});
    }
    const hypothetical=!$(targetId(f)).checked;
    $('copyHint').replaceChildren();
    add($('copyHint'),'span',hypothetical?tr('仅试看，尚未勾选','Preview only · Not checked')
      :item.diff.length+tr(' 项改动',item.diff.length===1?' change':' changes'));
    if (item.skipped.length) add($('copyHint'),'span',tr('保留手改 · ','Kept manual · ')+item.skipped.map(fieldName).join(' / '),'warning');
    if (!cameras.has(f)) cameras.set(f,camera());
    for (const [values,label] of [[f.values,tr('同步前','Before')],[item.change.after.values,tr('同步后预览','After · preview')]]) {
      const pane=add(area,'div','','copyPane');
      const view=add(pane,'button','','view');
      view.setAttribute('aria-label',label+' · '+num(f.id)+tr(' · 放大或拖动',' · Zoom or pan'));
      scope.bind(view,photo(view,f,values),crop(f).aspect,cameras.get(f));
      add(pane,'span',label);
    }
    scope.paint();
  }

  // A field only belongs in the shared summary if every selected photo will
  // actually change to that value. Record each distinct starting value once.
  function summarize() {
    const box=$('copyCommon');
    const common=new Set();
    if (review.length<2) return common;
    for (const key of review[0].diff) {
      const next=review[0].change.after.values[key];
      if (!review.every(item=>item.diff.includes(key) && item.change.after.values[key]===next)) continue;
      if (!common.size) add(box,'h3',tr('共同改动','Shared changes')+' · '+review.length+tr(' 张',' photos'));
      common.add(key);
      const origins=new Map();
      for (const {frame,change} of review) {
        const old=change.before.values[key];
        if (!origins.has(old)) origins.set(old,[]);
        origins.get(old).push(num(frame.id));
      }
      const line=add(box,'div','','copyField');
      line.dataset.key=key;
      add(line,'span',fieldName(key));
      const old=origins.size===1?fieldValue(key,origins.keys().next().value)+' ':'';
      add(line,'b',old+'→ '+fieldValue(key,next));
      if (origins.size>1) {
        for (const [value,ids] of origins) {
          add(line,'small',ids.join(' / ')+tr('　原值 ','　From ')+fieldValue(key,value));
        }
      }
    }
    return common;
  }

  function reviewRows() {
    const common=summarize();
    for (const {frame,diff,skipped,change} of review) {
      const row=add($('changes'),'button','','change');
      row.dataset.id=frame.id;
      row.onclick=()=>inspect(frame);
      add(row,'b',num(frame.id));
      const detail=add(row,'span','','copyDetail');
      const old=key=>fieldValue(key,change.before.values[key]);
      for (const key of skipped) {
        add(detail,'span',tr('保留手改 · ','Kept manual · ')+fieldName(key)+' '+old(key),'warning');
      }
      for (const key of diff) {
        const manual=change.before.manual.has(key);
        if (common.has(key)) {
          if (manual) add(detail,'span',tr('覆盖手改 · ','Replace manual · ')+fieldName(key),'warning');
          continue;
        }
        const prefix=manual?tr('覆盖手改 · ','Replace manual · '):'';
        const values=old(key)+' → '+fieldValue(key,change.after.values[key]);
        add(detail,'span',prefix+fieldName(key)+' '+values,manual?'warning':'');
      }
      if (!diff.length) add(detail,'span',tr('无改动','Unchanged'));
      else if (!detail.childElementCount) add(detail,'span',tr('仅共同改动','Shared changes only'));
    }
  }

  function setReview(on) {
    review=on?selected().map(plan):null;
    $('copyTitle').textContent=on?tr('核对改动','Review changes'):tr('同步定调','Copy style');
    for (const id of ['chooseCopy','checkCopy','copySelect','copyBrowse']) $(id).hidden=on;
    for (const id of ['reviewCopy','changeCopy','applyCopy','copySelected']) $(id).hidden=!on;
    for (const id of ['copyLatest','copyPinned']) $(id).disabled=on;
    $('changes').replaceChildren();
    $('copyCommon').replaceChildren();
    dialog.querySelector('.copyRail').scrollTop=0;
    for (const tile of $('targets').children) {
      const box=tile.querySelector('input');
      tile.hidden=on&&!box.checked;
      box.disabled=on;
    }
    if (!on) {
      refresh();
      return;
    }
    reviewRows();
    const count=review.filter(item=>item.diff.length).length;
    $('copySelected').textContent=tr('已勾选 ','Selected · ')+review.length+tr(' 张','');
    $('copyCount').textContent=count?tr('确认后可整步撤销','Undo as one step') :
      tr('所选项目已一致或受手改保护','Selected fields match or are protected');
    // Keep manual exceptions visible even when their rows scroll out of view.
    const manual=review.filter(item=>item.skipped.length || item.diff.some(key=>item.change.before.manual.has(key)));
    if (manual.length) {
      const action=$('override').checked?tr('覆盖手改','Replace manual edits'):tr('保留手改','Keep manual edits');
      add($('copyCount'),'span','　'+action+' · '+manual.map(item=>num(item.frame.id)).join(' / '),'warning');
    }
    $('applyCopy').disabled=!count;
    $('applyCopy').textContent=count?tr('同步到 ','Apply to ')+count+tr(' 张',count===1?' photo':' photos'):tr('无需同步','No changes');
    inspect(review.some(item=>item.frame===focused)?focused:review[0].frame);
    $('changeCopy').focus();
  }

  function selectTargets(usePicks) {
    for (const f of targets) $(targetId(f)).checked=usePicks && f.picked;
    checkedOnly=usePicks;
    if (usePicks && !focused?.picked) focused=selected()[0];
    refresh();
  }
  $('sync').onclick=()=>{
    if (proof || dialog.open) return;
    translateCopy();
    $('options').replaceChildren();
    for (const key of copyFields) {
      const row=add($('options'),'label','','option');
      checkbox(row,key,fieldName(key),defaults.has(key)).onchange=refresh;
      add(row,'span',fieldName(key));
      add(row,'small');
    }
    source=null;
    cameras.clear();
    $('copyPreview').classList.toggle('gray',$('stage').classList.contains('gray'));
    chooseSource(stylePhoto,stylePhoto===ref.source && changedRef());
    setReview(false);
    dialog.showModal();
    scope.paint();
    $('targets').querySelector('[aria-current=true]')?.scrollIntoView({block:'nearest',inline:'nearest'});
  };
  $('copyLatest').onclick=()=>chooseSource(stylePhoto);
  $('copyPinned').onclick=()=>chooseSource(ref);
  $('copyMinus').onclick=()=>scope.step(-1);
  $('copyPlus').onclick=()=>scope.step(1);
  $('copyFit').onclick=scope.fit;
  $('copyPrev').onclick=()=>browse(-1);
  $('copyNext').onclick=()=>browse(1);
  $('copyAll').onclick=()=>{checkedOnly=false;refresh();};
  $('copyChecked').onclick=()=>{
    checkedOnly=true;
    if (!$(targetId(focused)).checked) focused=selected()[0];
    refresh();
  };
  $('override').onchange=refresh;
  $('pickTargets').onclick=()=>selectTargets(true);
  $('clearTargets').onclick=()=>selectTargets(false);
  $('checkCopy').onclick=()=>setReview(true);
  $('changeCopy').onclick=()=>{setReview(false);$('checkCopy').focus();};
  $('applyCopy').onclick=()=>{
    if (!dialog.open || !review || pending) return;
    const changes=review.filter(item=>item.diff.length).map(item=>item.change);
    if (!changes.length) return;
    review=null;
    commitCopy(sourceFrame(),changes);
  };
  $('cancelCopy').onclick=()=>dialog.close();
  dialog.addEventListener('close',()=>{
    if (dialog.open) return;
    scope.clear();
    $('copyPreview').replaceChildren();
    review=null;
  });
  window.addEventListener('blur',scope.cancel);
  dialog.onkeydown=e=>{
    if (e.isComposing || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.repeat && ['Enter',' '].includes(e.key)) {e.preventDefault();return;}
    if (e.key==='ArrowLeft'||e.key==='ArrowRight') {
      browse(e.key==='ArrowRight'?1:-1);
    } else if (e.key==='0') scope.fit();
    else if (e.key==='+'||e.key==='=') scope.step(1);
    else if (e.key==='-') scope.step(-1);
    else return;
    e.preventDefault();
  };
}
