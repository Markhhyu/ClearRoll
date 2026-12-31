'use strict';
// Zoom is relative to fit. Each camera belongs to a photo, never to a DOM node.
function camera() { return {scale:1, x:.5, y:.5}; }

function inspector(report,onMotion) {
  let views = [], active, drag, raf;
  const limit = (v, min, max) => Math.max(min,Math.min(max,v));
  function geometry(v) {
    const rect = v.node.getBoundingClientRect();
    const {scale,x,y} = v.pos;
    const width = Math.min(rect.width,rect.height*v.aspect)*scale;
    const height = width/v.aspect;
    const offset = (size, outer, center) => size<=outer ? (outer-size)/2 :
      limit(outer/2-center*size,outer-size,0);
    return {rect,width,height,left:offset(width,rect.width,x),top:offset(height,rect.height,y)};
  }
  function paint() {
    for (const v of views) {
      const {width,height,left,top} = geometry(v);
      Object.assign(v.image.style,{width:width+'px',height:height+'px',transform:'translate('+left+'px,'+top+'px)'});
      v.node.classList.toggle('large',v.pos.scale>1);
    }
    if (active) report(active.pos.scale);
  }
  function queue() {
    if (!raf) raf = requestAnimationFrame(()=>{raf=0;paint();});
  }
  const observer = new ResizeObserver(paint);
  function zoom(scale, v=active, x, y, center=false) {
    if (!v || drag) return;
    const g=geometry(v);
    if (!g.width || !g.height) return;
    const dx=g.rect.width/2, dy=g.rect.height/2;
    x ??= dx;
    y ??= dy;
    const next=limit(scale,1,8);
    const ratio=next/v.pos.scale;
    function anchor(pixel,offset,size,mid) {
      const point=(pixel-offset)/size;
      return limit(point+(center ? 0 : mid-pixel)/(size*ratio),0,1);
    }
    const previous={...v.pos};
    Object.assign(v.pos, next===1 ? camera() : {
      scale:next, x:anchor(x,g.left,g.width,dx), y:anchor(y,g.top,g.height,dy),
    });
    onMotion?.(v.pos,previous);
    active=v;
    queue();
  }
  function bind(node,image,aspect,pos) {
    const v={node,image,aspect,pos};
    active=v;
    views.push(v);
    observer.observe(node);
    node.addEventListener('wheel',e=>{
      e.preventDefault();
      if (!e.deltaY) return;
      const r=node.getBoundingClientRect();
      const delta=limit(e.deltaY*(e.deltaMode===0 ? 1 : 16),-250,250);
      zoom(pos.scale*Math.exp(-delta*.0026),v,e.clientX-r.left,e.clientY-r.top);
    },{passive:false});
    node.onpointerdown=e=>{
      if (drag || !e.isPrimary || e.button!==0) return;
      active=v;
      const g=geometry(v);
      node.setPointerCapture(e.pointerId);
      drag={v,id:e.pointerId,x:e.clientX,y:e.clientY,g,moved:false,
        positions:views.map(view=>[view.pos,{...view.pos}])};
    };
    node.onpointermove=e=>{
      if (drag?.v!==v || drag.id!==e.pointerId) return;
      const dx=e.clientX-drag.x, dy=e.clientY-drag.y;
      if (!drag.moved && Math.hypot(dx,dy)<4) return;
      drag.moved=true;
      if (pos.scale===1) return;
      node.classList.add('panning');
      const previous={...pos};
      const {rect,left,top,width,height}=drag.g;
      if (width>rect.width) pos.x=limit((rect.width/2-left-dx)/width,rect.width/(2*width),1-rect.width/(2*width));
      if (height>rect.height) pos.y=limit((rect.height/2-top-dy)/height,rect.height/(2*height),1-rect.height/(2*height));
      onMotion?.(pos,previous);
      queue();
    };
    node.onpointerup=node.onpointercancel=node.onlostpointercapture=e=>{
      if (drag?.v!==v || drag.id!==e.pointerId) return;
      const {moved,g,x,y}=drag;
      if (e.type!=='pointerup') { cancel(); return; }
      drag=null;
      node.classList.remove('panning');
      if (!moved && Math.hypot(e.clientX-x,e.clientY-y)<4) {
        zoom(pos.scale>1 ? 1 : 2.5,v,x-g.rect.left,y-g.rect.top,true);
      }
    };
    // Mouse clicks were handled at pointerup, including suppressed clicks after a pan.
    node.onclick=e=>{if (!e.detail) zoom(pos.scale>1 ? 1 : 2.5,v);};
  }
  function cancel() {
    if (!drag) return;
    for (const [pos,start] of drag.positions) Object.assign(pos,start);
    drag.v.node.classList.remove('panning');
    drag=null;
    queue();
  }
  function clear() {
    cancel();
    observer.disconnect();
    views=[];
    active=null;
  }
  return {bind,clear,paint,cancel, busy:()=>!!drag, fit:()=>zoom(1),
    step:delta=>{if (active) zoom(active.pos.scale*1.3**delta);}};
}
