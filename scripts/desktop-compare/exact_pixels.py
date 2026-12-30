"""Offline K916 visual audit. Display only an identical crop of GPU receipts."""
import base64
import json
from pathlib import Path
import sys

import numpy as np


def records(folder, kind, policies):
    doc = json.loads((folder / "complete.json").read_text(encoding="utf-8-sig"))
    rows = {(r["arm"], r["policy"]): r for r in doc["rows"] if r["block"] == 0}
    if (doc["kind"] != kind or doc["pilot"] is not True or len(rows) != len(doc["rows"])
            or set(rows) != {(a, p) for a in "TQR" for p in policies}):
        raise ValueError("expected complete GPU diagnostic batch")
    return rows


def crop(folder, row, key, seq):
    if row["checks"][key] not in (0, 1) or type(seq) is not int or not 1 <= seq <= 240:
        raise ValueError("invalid checkpoint")
    path = folder / f"0-{row['arm']}{row['policy']}" / f"pixels-{seq}.rgba"
    source = np.fromfile(path, dtype=np.uint8).reshape(640, 960, 4)
    if not np.all(source[:, :, 3] == 255):
        raise ValueError("non-opaque readback")
    # Fixed before inspection. Below the flat landmark, over the fine Bayer pattern.
    rgb = source[224:464, 320:640, :3]
    return dict(seq=seq, rgb=base64.b64encode(rgb.tobytes()).decode("ascii"))


def build(drag_dir, nav_dir, output):
    drag = records(drag_dir, "drag", "HLKX")
    nav = records(nav_dir, "nav", "EDB")
    data = {}
    for a in "TQR":
        for i in (22, 67, 89, 90):
            images = []
            for policy in "HKL":
                r = drag[a, policy]
                prefix = "H" if policy == "L" and i == 90 else policy
                key = f"{prefix}{i}"
                frame, = [f for f in r["gesture"]["frames"] if f["i"] == i and f["key"] == key]
                images.append(crop(drag_dir, r, key, frame["seq"]))
            data[a + str(i)] = images
        for photo in "BC":
            images = []
            for policy, stage in (("D", "live"), ("B", "half"), ("B", "live")):
                r = nav[a, policy]
                step, = [s for s in r["steps"] if s["photo"] == photo]
                images.append(crop(nav_dir, r, photo + stage, step["stages"][stage]["seq"]))
            data[a + photo] = images
    # Store only RGB from verified opaque data. No compression or remote codec needed.
    html = HTML.replace("@@DATA@@", json.dumps(data, separators=(",", ":")))
    if len(html.encode("utf8")) > 20_000_000:
        raise ValueError("report budget")
    with output.open("x", encoding="utf-8") as f:
        f.write(html)


HTML = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>ClearRoll · GPU 像素复核</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f7fa;color:#192f45;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1160px;margin:auto;padding:42px 26px}header{color:#385775;font:bold 12px system-ui;letter-spacing:2px}
h1{font-size:clamp(26px,4vw,40px);margin:20px 0 0}p{color:#516b84;margin:4px 0 20px}
nav{display:flex;flex-wrap:wrap;gap:12px 24px;margin:26px 0}
select{font:inherit;color:inherit;border:1px solid #c4cfde;border-radius:7px;background:white;margin-left:9px;padding:8px}
section{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
article{background:white;border:1px solid #dae2eb;border-radius:12px;padding:15px}
h2{font-size:17px;margin:0 0 12px}figure{position:relative;margin:auto;max-width:320px}
canvas{display:block;width:100%;image-rendering:pixelated;cursor:crosshair}
i{position:absolute;pointer-events:none;transform:translate(-50%,-50%);width:12px;height:12px;border:1px solid white;outline:1px solid #11283f;border-radius:50%}
small,output{display:block;font-size:13px;color:#506680;margin-top:11px}output{font-weight:bold;color:#1b5777}
#detail{background:#e7eff8;padding:11px 15px;margin-top:18px;border-radius:8px;font-size:14px}
footer{color:#516b84;font-size:13px;margin-top:18px}
@media(max-width:870px){section{grid-template-columns:1fr}main{padding:20px 4vw}article{max-width:352px;width:100%;margin:auto}}
</style><main>
<header>CLEARROLL　/　PIXEL REVIEW</header>
<h1>逐帧核对预览细节</h1>
<p>真实 GPU 读回 · 合成 Bayer DNG · 同一位置的 320 × 240 像素</p>
<nav>
<label>画布<select id="arm"><option value="T">Tauri · WebView2</option><option value="Q">Qt Quick · Vulkan</option><option value="R">Rust · wgpu</option></select></label>
<label>示例<select id="sample"><option value="22">拖动 · 输入 22</option><option value="67">拖动 · 输入 67</option><option value="89">拖动 · 输入 89</option><option value="90">拖动 · 松手 90</option><option value="B">换片 · B 3456 万</option><option value="C">换片 · C 4544 万</option></select></label>
<label>模式<select id="mode"><option value="sync">同步原图</option><option value="diff">绝对差 ×16</option></select></label>
</nav>
<p id="caption"></p>
<section id="tiles"></section>
<div id="detail"></div>
<footer>从 960 × 640 画布的 (320, 224) 开始截取，输入从 0 编号。移动指针可同步读取原始 RGB。误差仅统计此区域，逐通道绝对差放大 16 倍并截断至 255，黑色对应零差异。独立诊断帧不用于性能统计。</footer>
</main>
<script>
'use strict';
const source=@@DATA@@,$=id=>document.getElementById(id);
const tiles=$('tiles'),w=320,h=240;
let rgb=[],x=160,y=120;
function point(){
 const off=(y*w+x)*3;
 $('detail').textContent='画布坐标 ('+(320+x)+', '+(224+y)+')　·　原始 RGB';
 for(const [j,el] of [...tiles.children].entries()){
   const mark=el.querySelector('i');
   mark.style.left=(x+.5)*100/w+'%';mark.style.top=(y+.5)*100/h+'%';
   el.querySelector('output').textContent='RGB　'+rgb[j].slice(off,off+3).join('　');
 }
}
function render(){
 const id=$('sample').value,diff=$('mode').value==='diff',nav=['B','C'].includes(id);
 const frames=source[$('arm').value+id];
 const labels=nav?['D · 正常预览','B · 临时半幅','B · 升级后正常预览']:
   ['H · 正常冲印',id==='90'?'K · 校正前首次反馈':'K · 插值反馈',id==='90'?'L · 已恢复正常冲印':'L · 半尺度冲印'];
 $('caption').textContent=(diff?'左侧保留参照原图，另两幅显示与它的绝对差。':'三幅均显示未放大差异的画布原始像素。')+
   (nav?'换片中的临时首帧和正常预览分开比较。':'使用相同输入序号，K 与 L 在松手时的首幅反馈可能处于不同画质档。');
 tiles.replaceChildren();
 rgb=frames.map(f=>Uint8Array.from(atob(f.rgb),c=>c.charCodeAt(0)));
 frames.forEach((frame,j)=>{
   const el=document.createElement('article');
   el.innerHTML='<h2>'+labels[j]+'</h2><figure><canvas width="320" height="240"></canvas><i></i></figure><small></small><output></output>';
   tiles.appendChild(el);
   const canvas=el.querySelector('canvas'),ctx=canvas.getContext('2d'),im=ctx.createImageData(w,h);
   let sum=0,max=0;
   for(let k=0;k<w*h;k++){
     for(let c=0;c<3;c++){
       const n=3*k+c,value=rgb[j][n],d=Math.abs(value-rgb[0][n]);
       sum+=d;max=Math.max(max,d);
       im.data[4*k+c]=diff&&j?d*16:value;
     }
     im.data[4*k+3]=255;
   }
   ctx.putImageData(im,0,0);
   el.querySelector('small').textContent='回执 '+frame.seq+'　·　'+(j?'平均绝对差 '+(sum/(w*h*3)).toFixed(3)+'　峰值 '+max:'参照图');
   canvas.setAttribute('aria-label',labels[j]);
   canvas.onpointermove=e=>{
     const box=canvas.getBoundingClientRect();
     x=Math.max(0,Math.min(w-1,Math.floor((e.clientX-box.left)*w/box.width)));
     y=Math.max(0,Math.min(h-1,Math.floor((e.clientY-box.top)*h/box.height)));
     point();
   };
 });
 point();
}
for(const id of ['arm','sample','mode'])$(id).onchange=render;
render();
</script></html>"""


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
