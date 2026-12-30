"""Offline K916 viewer. Embed only allowlisted numeric measurements and enums."""
import json
import math
from pathlib import Path
import sys


def numbers(item, keys):
    result = {k: item[k] for k in keys.split()}
    if any(type(v) not in (float, int) or not math.isfinite(v) for v in result.values()):
        raise ValueError("non-numeric result")
    return result


def read(path, kind, policies):
    batch = json.loads(path.read_text(encoding="utf-8-sig"))
    if batch["pilot"] is not False or batch.get("kind", kind) != kind:
        raise ValueError("expected a formal batch")
    missing = {(a, b, p) for a in "TQR" for b in range(6) for p in policies}
    data = {}
    for row in batch["rows"]:
        a, b, p = row["arm"], row["block"], row["policy"]
        if type(b) is not int or (a, b, p) not in missing:
            raise ValueError("invalid run or duplicate")
        missing.remove((a, b, p))
        key = f"{a}{b}{p}"
        if kind == "drag":
            g = row["gesture"]
            frames = [numbers(z, "i begin end host") for z in g["frames"]]
            arrivals = g["arrivals"]
            if len(arrivals) != 91 or any(type(t) not in (float, int) for t in arrivals):
                raise ValueError("input count or type")
            if not frames or sum(f["i"] == 90 for f in frames) != (2 if p == "K" else 1):
                raise ValueError("missing release")
            data[key] = dict(**numbers(g, "feedback release full prep edit"), **numbers(row, "total"),
                             arrivals=arrivals, frames=frames)
        else:
            if sorted(s["photo"] for s in row["steps"]) != ["B", "C"]:
                raise ValueError("missing photo")
            for s in row["steps"]:
                data[key + s["photo"]] = numbers(s, "first live full solve total decode open upgrade")
    if missing:
        raise ValueError("incomplete run")
    return data


HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>ClearRoll · 拖动与换片实测</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f7fa;color:#192f45;font:15px/1.6 system-ui,"Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1250px;margin:auto;padding:38px 4vw}header,.row,.legend,.filters{display:flex;flex-wrap:wrap;align-items:center;gap:10px 20px}
header,.row{justify-content:space-between}header{font-size:12px;font-weight:750;letter-spacing:2px;color:#33577a}
h1{font-size:clamp(28px,4vw,44px);margin:24px 0 0;letter-spacing:-1px}h2{font-size:22px;margin:0}
p,small,.legend,label{color:#536882}p{margin:5px 0 20px}small,.legend,label{font-size:13px}
select,button{font:inherit;color:inherit;background:white;border:1px solid #ced8e4;border-radius:8px;padding:7px 10px;cursor:pointer}
select{margin-left:6px}select:hover,button:hover{border-color:#235ca8}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:15px 0 24px}
.card,section{padding:20px;background:white;border-radius:14px;border:1px solid #dfe5ec}
.card{text-align:left;display:block;width:100%}.card[aria-pressed=true]{box-shadow:inset 0 0 0 1px #2668b6;border-color:#2668b6}
.card b{font-size:16px}.bar{display:grid;align-items:center;grid-template-columns:18px 1fr 58px;gap:8px;margin-top:13px;font-size:13px}
.track{background:#edf1f5;border-radius:3px;overflow:hidden}.track i{display:block;height:10px}.bar strong{text-align:right}
section{margin-top:16px}section p{font-size:14px;margin:8px 0 14px}.legend{margin:10px 0}.swatch{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}
.scroll{overflow-x:auto}svg{display:block;min-width:760px;width:100%;font:13px system-ui,"Microsoft YaHei";fill:#38516a}
table{width:100%;text-align:right;font-size:14px;border-collapse:collapse;white-space:nowrap}td,th{border-bottom:1px solid #e7ecf2;padding:10px 9px}
th{font-size:13px;color:#536882;background:#f6f8fb}th:first-child,td:first-child{text-align:left}
td:first-child{font-weight:650}footer{margin:24px 0;color:#536882;font-size:13px}
#tip{background:#f0f5fb;border-radius:6px;padding:7px 10px;display:block;margin:6px 0 14px}
@media(max-width:760px){main{padding:22px 4vw}.grid{grid-template-columns:1fr;gap:8px}.card,section{padding:14px}.bar{margin-top:6px}h2{font-size:19px}}
</style></head><body><main>
<header><span>CLEARROLL　/　RESEARCH</span><span>06 轮配对　·　单机实测</span></header>
<h1>从拖动曝光到切换大图</h1>
<p>同一成像宿主，三种桌面画布。时间单位为毫秒，计时截至 GPU 完成回执。</p>
<div class="row"><h2>六轮中位数</h2><label>比较指标<select id="metric">
<option value="release">拖动 · 松手到正常预览</option><option value="feedback">拖动 · 松手到首次反馈</option>
<option value="count">拖动 · 有反馈的不同输入数</option><option value="prep">拖动 · 准备</option>
<option value="full">拖动 · 松手到精细预览</option><option value="edit">拖动 · 编辑至导出</option>
<option value="total">拖动 · 启动至退出</option>
<option value="nfirst">换片 · 首帧</option><option value="nlive">换片 · 正常预览</option>
<option value="nfull">换片 · 精细预览</option><option value="ntotal">换片 · 补测完成</option>
</select></label></div>
<div id="key" class="legend"></div><div id="cards" class="grid"></div>
<div class="row"><h2>逐轮查看</h2><div class="filters">
<label>桌面<select id="arm"><option value="T">Tauri · WebView2</option><option value="Q">Qt Quick · Vulkan</option><option value="R">Rust · wgpu</option></select></label>
<label>轮次<select id="block"></select></label></div></div>
<section><div class="row"><h2>胶片曝光拖动</h2><label>时间轴<select id="zoom">
<option value="tail">末段放大</option><option value="all">完整手势及精细预览</option></select></label></div>
<p>零点为每条轨迹实际松手时刻。小点是画布回执。K 的末值先插值，再用正常冲印校正，同一输入只计一次。线上数字为正常预览到达时间。</p>
<div id="symbols" class="legend"></div>
<div class="scroll"><svg id="drag" viewBox="0 0 1040 285" role="img" aria-label="相对松手的四种拖动时间线"></svg></div>
<small id="tip" aria-live="off"></small>
<div class="scroll"><table><thead><tr><th>策略</th><th>有效输入 / 91</th><th>准备</th><th>首次反馈</th><th>正常预览</th><th>精细预览</th><th>最长间隔</th><th>编辑计时</th></tr></thead><tbody id="frames"></tbody></table></div>
<small>首次反馈、正常预览和精细预览均从松手起算。圆点和方块重合表示同时完成。最长间隔从首个输入到正常预览，包含末值校正。编辑计时包含准备、手势、精细预览、核验与导出。</small>
</section>
<section><div class="row"><h2>大图换片</h2><label>选片<select id="photo"><option value="B">B · 3456 万像素</option><option value="C">C · 4544 万像素</option></select></label></div>
<p>从选片开始累计。B 策略先展示半尺寸解码图，再升级为正常解码。半尺寸首帧仅供临时查看。柱上数字为正常预览到达时间。</p>
<div id="stages" class="legend"></div>
<div class="scroll"><svg id="nav" viewBox="0 0 1040 220" role="img" aria-label="换片分段耗时"></svg></div>
<div class="scroll"><table><thead><tr><th>策略</th><th>打开</th><th>其中解码</th><th>首帧</th><th>升级耗时</th><th>正常预览</th><th>精细预览</th><th>测光耗时</th><th>补测完成</th></tr></thead><tbody id="steps"></tbody></table></div>
<small>解码计入打开阶段。升级和测光列为单项耗时，其余为自选片起的累计时间。未主动预取，保留系统文件缓存。</small>
</section><footer>合成 Bayer DNG · 独立实验画布 · 不含桌面合成与显示器延迟。插值和降档帧均为近似预览。柱形图同指标共用零起点和刻度。</footer></main>
<script>
'use strict';
const D=@@D@@,N=@@N@@,$=id=>document.getElementById(id),v=id=>$(id).value;
const drag=['H','L','X','K'],nav=['E','D','B'],arms=['T','Q','R'];
const names={T:'Tauri · WebView2',Q:'Qt Quick · Vulkan',R:'Rust · wgpu',H:'正常冲印',L:'半尺度预览',X:'临时状态',K:'曝光插值',E:'正常手动',D:'延后测光',B:'半幅升级'};
const color={H:'#3b629a',L:'#ce7724',X:'#18836e',K:'#7353b6',E:'#3b629a',D:'#18836e',B:'#ce7724'};
const fmt=n=>n.toFixed(1),med=a=>{a.sort((x,y)=>x-y);return (a[2]+a[3])/2};
const legend=items=>items.map(([c,t])=>`<span><i class="swatch" style="background:${c}"></i>${t}</span>`).join('');
const count=g=>new Set(g.frames.map(f=>f.i)).size;
const current=p=>v('arm')+v('block')+p;
const row=(p,cells)=>`<tr><td>${p}　${names[p]}</td>${cells.map(x=>`<td>${typeof x==='number'?fmt(x):x}</td>`).join('')}</tr>`;
function overview(){
 const k=v('metric'),isNav=k.startsWith('n'),pol=isNav?nav:drag;
 const values=arms.map(a=>pol.map(p=>med(Array.from({length:6},(_,b)=>{
   if(isNav)return N[a+b+p+v('photo')][k.slice(1)];
   const g=D[a+b+p];return k==='count'?count(g):g[k];
 }))));
 const max=Math.max(1,...values.flat());
 $('key').innerHTML=legend(pol.map(p=>[color[p],p+' '+names[p]]))+(isNav?'　当前图 '+v('photo'):'');
 $('cards').innerHTML=arms.map((a,i)=>`<button class="card" data-arm="${a}" aria-pressed="${a===v('arm')}"><b>${names[a]}</b>${pol.map((p,j)=>{
   const n=values[i][j];
   return `<span class="bar">${p}<span class="track"><i style="background:${color[p]};width:${n/max*100}%"></i></span><strong>${fmt(n)}</strong></span>`;
 }).join('')}</button>`).join('');
}
const line=(x,y,x2,y2,c,w=1)=>`<line x1="${x}" y1="${y}" x2="${x2}" y2="${y2}" stroke="${c}" stroke-width="${w}"/>`;
const label=(x,y,t,anchor='start')=>`<text x="${x}" y="${y}" text-anchor="${anchor}">${t}</text>`;
function scale(lo,hi,tick,height){
 const x=t=>136+(t-lo)/(hi-lo)*851;
 let grid='';
 for(let t=lo;t<=hi;t+=tick){
   grid+=line(x(t),28,x(t),height-30,'#e4eaf1')+label(x(t),height-10,t,'middle');
 }
 return [x,grid];
}
const hint='指向回执点，查看对应的输入序号、帧龄和处理耗时。';
function timeline(){
 const data=drag.map(p=>D[current(p)]),tail=v('zoom')==='tail';
 const tick=tail?50:250,lo=tail?-150:-tick*Math.ceil(Math.max(...data.map(g=>g.arrivals[90]))/tick);
 const hi=tick*Math.ceil(Math.max(...data.map(g=>g[tail?'release':'full']))/tick);
 const [x,grid]=scale(lo,hi,tick,285);
 let s=grid+line(x(0),24,x(0),255,'#ae394b',2)+label(x(0),16,'松手','middle');
 $('frames').innerHTML=data.map((g,j)=>{
   const p=drag[j],y=57+j*56,zero=g.arrivals[90];
   let prior=g.arrivals[0],gap=0;
   s+=label(4,y+4,p+'   '+names[p])+line(x(lo),y,x(hi),y,'#dce4ec');
   for(const f of g.frames){
     gap=Math.max(gap,f.end-prior);prior=f.end;
     const t=f.end-zero;
     if(t<lo||t>hi)continue;
     const tip=`${p}　输入 ${f.i+1}/91　回执 ${fmt(t)} ms　帧龄 ${fmt(f.end-g.arrivals[f.i])} ms　处理 ${fmt(f.host)} ms`;
     s+=`<g data-tip="${tip}">${line(x(Math.max(lo,f.begin-zero)),y,x(t),y,color[p],2)}<circle cx="${x(t)}" cy="${y}" r="3.1" fill="${color[p]}"/></g>`;
   }
   const fx=x(g.feedback),rx=x(g.release);
   s+=`<circle cx="${fx}" cy="${y}" r="7" fill="#dd821d"/><rect x="${rx-4}" y="${y-4}" width="8" height="8" fill="#075953" stroke="white"/>`;
   s+=label(rx,y-12,fmt(g.release)+' ms','middle');
   if(!tail)s+=`<circle cx="${x(g.full)}" cy="${y}" r="5" fill="#304a85"/>`;
   return row(p,[count(g)+'/91',g.prep,g.feedback,g.release,g.full,gap,g.edit]);
 }).join('');
 $('symbols').innerHTML=legend([['#ae394b','松手'],['#dd821d','首次反馈'],['#075953','正常预览 / 插值校正'],...(tail?[]:[['#304a85','精细预览']])]);
 $('drag').innerHTML=s;
 $('tip').textContent=hint;
}
function navigation(){
 const data=nav.map(p=>N[current(p)+v('photo')]),tick=100;
 const [x,grid]=scale(0,Math.ceil(Math.max(...data.map(z=>z.total))/tick)*tick,tick,220);
 const items=[['#59799c','打开'],['#f1bd67','临时预览'],['#c3752d','升级'],['#278c7d','正常预览'],['#8071c3','精细预览'],['#acbac9','补测至完成']];
 $('stages').innerHTML=legend(items);
 let s=grid;
 $('steps').innerHTML=data.map((d,j)=>{
   const p=nav[j],y=50+j*56,bounds=[0,d.open,p==='B'?d.first:d.open,p==='B'?d.first+d.upgrade:d.open,d.live,d.full,d.total];
   s+=label(4,y+5,p+'   '+names[p]);
   items.forEach(([c,t],i)=>{
     const a=bounds[i],b=bounds[i+1];
     if(b>a)s+=`<rect x="${x(a)}" y="${y-11}" width="${x(b)-x(a)}" height="22" fill="${c}"><title>${t}　${fmt(b-a)} ms</title></rect>`;
   });
   s+=label(x(d.live),y-16,fmt(d.live)+' ms','middle');
   return row(p,[d.open,d.decode,d.first,d.upgrade,d.live,d.full,d.solve,d.total]);
 }).join('');
 $('nav').innerHTML=s;
}
function render(){overview();timeline();navigation()}
$('block').innerHTML=Array.from({length:6},(_,i)=>`<option value="${i}">第 ${i+1} 轮</option>`).join('');
$('cards').onclick=e=>{const card=e.target.closest('button');if(card){$('arm').value=card.dataset.arm;render()}};
$('drag').onpointermove=e=>{$('tip').textContent=e.target.closest('[data-tip]')?.dataset.tip||hint};
$('drag').onpointerleave=()=>{$('tip').textContent=hint};
for(const k of ['arm','block','zoom','metric','photo'])$(k).onchange=render;
render();
</script></body></html>"""


if __name__ == "__main__":
    drag, nav, output = map(Path, sys.argv[1:])
    html = HTML
    for key, data in [("@@D@@", read(drag, "drag", "HLXK")), ("@@N@@", read(nav, "nav", "EDB"))]:
        html = html.replace(key, json.dumps(data, allow_nan=False, separators=(",", ":")))
    with output.open("x", encoding="utf-8") as out:
        out.write(html)
