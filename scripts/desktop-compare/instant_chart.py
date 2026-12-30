"""P527. Project only protocol constants and anonymous numeric timing into HTML."""
import json
from pathlib import Path
import sys

from instant_stats import ARMS, BLOCKS, DRAG, NAV, gesture, index, navigation, number


def selected(record, names):
    result = {k: record[k] for k in names.split()}
    if not all(number(x) for x in result.values()):
        raise ValueError("non-numeric field")
    return result


def project(drag, nav):
    # Derive keys from the fixed design. Never serialize raw rows or metadata.
    d = index(drag, "drag", DRAG)
    n = index(nav, "nav", NAV)
    gestures, visits = {}, {}
    for arm in ARMS:
        for block in BLOCKS:
            prefix = arm + str(block)
            for policy in DRAG:
                row = d[arm, block, policy]
                stats = gesture(row)
                item = selected(stats, "first wait95 inputs held early gap tail_gap feedback "
                                       "release full prep anchors edit")
                g = row["gesture"]
                # gesture validates the full clock, generation order and correction.
                item["arrivals"] = g["arrivals"]
                item["frames"] = [[f["i"], f["begin"], f["end"], f["host"],
                                   ("native", "blend", "knot").index(f["kind"])]
                                  for f in g["frames"]]
                gestures[prefix + policy] = item
            for policy in NAV:
                steps = navigation(n[arm, block, policy])
                for photo in "BC":
                    visits[prefix + policy + photo] = selected(
                        steps[photo], "open decode display live full solve total")
    return gestures, visits


def build(drag_path, nav_path, output):
    drag, nav = [json.loads(p.read_text(encoding="utf-8-sig")) for p in (drag_path, nav_path)]
    data = project(drag, nav)
    html = HTML.replace("@@NUMERIC@@", json.dumps(data, allow_nan=False, separators=(",", ":")))
    with output.open("x", encoding="utf-8") as file:
        file.write(html)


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

#sub{font-size:14px}#caption{color:#194e7b;font-weight:650}
#clock text,#nav text{pointer-events:none}
svg .point{cursor:crosshair}svg .point:hover circle{r:6}
button:focus-visible,select:focus-visible{outline:3px solid #8cb7ed}
</style></head><body><main>
<header><span>CLEARROLL　/　RESEARCH</span><span>06 轮配对　·　单机实测</span></header>
<h1>曝光拖动的最初 250 毫秒</h1>
<p>先看输入开始后多久收到第一幅画面，再看持续拖动和松手时的等待。时间单位为毫秒，计时截至 GPU 回执。</p>
<div class="row"><h2 id="headline">六轮中位数</h2><div class="filters">
<label id="scope">样本<select id="source"><option value="all">全部</option><option>A</option><option>B</option><option>C</option></select></label>
<label>比较指标<select id="metric">
<option value="early">前 250 毫秒回执数</option><option value="first">首幅画面等待</option>
<option value="wait95">全部输入等待 P95</option><option value="inputs">有反馈的输入数</option><option value="held">松手前回执数</option>
<option value="gap">全程最长间隔</option><option value="tail_gap">末段最长间隔</option>
<option value="feedback">松手到首次反馈</option><option value="release">松手到精确预览</option><option value="full">松手到精细预览</option>
<option value="prep">准备耗时</option><option value="edit">编辑至导出</option>
<option value="nopen">换片 · 打开</option><option value="nlive">换片 · 正常预览</option>
<option value="nfull">换片 · 精细预览</option><option value="ntotal">换片 · 全部完成</option></select></label>
</div></div>
<div id="key" class="legend"></div><div id="cards" class="grid"></div>
<div class="row"><h2>逐轮查看</h2><div class="filters">
<label>桌面<select id="arm"><option value="T">Tauri · WebView2</option><option value="Q">Qt Quick · Vulkan</option><option value="R">Rust · wgpu</option></select></label>
<label>轮次<select id="block"></select></label></div></div>
<section>
<div class="row"><h2>胶片曝光　<span id="caption"></span></h2>
<label>时间轴<select id="zoom"><option value="early">最初 250 毫秒</option><option value="all">完整手势</option><option value="tail">松手近景</option></select></label></div>
<p>K 和 I 都启用 P。K 在首次输入后建完九个锚点，I 按需生成缺失的锚点。插值属于近似反馈，松手后以精确冲印校正。</p>
<div class="legend" id="symbols"></div><div id="sub"></div>
<div class="scroll"><svg id="clock" role="img" viewBox="0 0 1080 341" aria-label="各策略按真实输入时钟对齐的画面回执"></svg></div>
<small id="tip"></small>
<div class="scroll"><table><thead><tr><th>策略</th><th>前 250 ms</th><th>首帧</th><th>有反馈 / 91</th><th>等待 P95</th><th>最长间隔</th><th>末段间隔</th><th>松手反馈</th><th>精确预览</th><th>精细预览</th></tr></thead><tbody id="frames"></tbody></table></div>
<small>等待从每次实际输入算到同序号或更新序号的首次回执。最长间隔含首次等待。末段计入最后反馈及精确校正前的间隔，校正不另计输入。最后三列均从松手起算。</small>
<details><summary>查看准备、回执类型和编辑总时间</summary>
<div class="scroll"><table><thead><tr><th>策略</th><th>准备</th><th>锚点数</th><th>正常冲印</th><th>插值</th><th>锚点回执</th><th>松手前回执</th><th>编辑至导出</th></tr></thead><tbody id="costs"></tbody></table></div>
<small>输入时钟已经启动，准备可能与输入重叠。编辑总时间按实际计时报告。</small></details></section>
<section><div class="row"><h2>大图首次换片</h2><label>目标图<select id="photo"><option value="B">B</option><option value="C">C</option></select></label></div>
<p>均无预测。D 延后测光，B 使用 RCD 合批，T 直接写入预览层，N 同时启用两者。柱上数字为从选片到正常预览的等待。</p>
<div class="legend" id="stages"></div>
<div class="scroll"><svg id="nav" role="img" viewBox="0 0 1080 267" aria-label="首次换片的分段耗时"></svg></div>
<div class="scroll"><table><thead><tr><th>策略</th><th>打开</th><th>解码耗时</th><th>显示耗时</th><th>正常预览</th><th>精细预览</th><th>测光耗时</th><th>全部完成</th></tr></thead><tbody id="steps"></tbody></table></div>
<small>打开、正常预览、精细预览和全部完成都是从选片开始的累计时间。另列的单项耗时已包含在相应阶段。</small>
</section><footer>匿名计时数据 · 无原片和像素 · 柱形图从零起算 · GPU 回执不含桌面合成和显示器延迟</footer></main>
<script>
'use strict';
const [D,N]=@@NUMERIC@@;
const $=id=>document.getElementById(id),v=id=>$(id).value;
const motion=[...'HPKI'],travel=[...'DBTN'],arms=[...'TQR'],photos='ABCCBA';
const blocks=Array.from(photos,(_,i)=>i);
const desktops=['Tauri · WebView2','Qt Quick · Vulkan','Rust · wgpu'];
const names={H:'正常冲印',P:'冲印常量复用',K:'首次补齐九点',I:'即时生成锚点',D:'延后测光',B:'RCD 合批',T:'预览层直写',N:'合批与直写'};
const colors=['#3b629a','#20866b','#c36e1e','#7353b6'],routes=['正常冲印','插值','锚点'];
const fmt=n=>n.toFixed(1),med=xs=>{xs.sort((a,b)=>a-b);const i=xs.length/2;return (xs[i-1]+xs[i])/2};
const current=p=>v('arm')+v('block')+p;
const legend=items=>items.map(([c,t])=>`<span><i class="swatch" style="background:${c}"></i>${t}</span>`).join('');
const row=(p,cells)=>`<tr><td>${p}　${names[p]}</td>${cells.map(x=>`<td>${typeof x==='number'?fmt(x):x}</td>`).join('')}</tr>`;

function overview(){
 const key=v('metric'),nav=key.startsWith('n'),policies=nav?travel:motion;
 const sample=blocks.filter(b=>nav||v('source')==='all'||photos[b]===v('source'));
 $('scope').hidden=nav;
 $('headline').textContent=nav?'换至 '+v('photo')+' · 六轮中位数':sample.length===6?'六轮中位数':'样本 '+v('source')+' · 两轮中位数';
 const data=arms.map(a=>policies.map(p=>med(sample.map(b=>nav?N[a+b+p+v('photo')][key.slice(1)]:D[a+b+p][key]))));
 const max=Math.max(1,...data.flat());
 $('key').innerHTML=legend(policies.map((p,j)=>[colors[j],p+' '+names[p]]));
 $('cards').innerHTML=arms.map((a,i)=>`<button class="card" data-arm="${a}" aria-pressed="${a===v('arm')}"><b>${desktops[i]}</b>${policies.map((p,j)=>{
   const n=data[i][j];
   return `<span class="bar">${p}<span class="track"><i style="background:${colors[j]};width:${n/max*100}%"></i></span><strong>${fmt(n)}</strong></span>`;
 }).join('')}</button>`).join('');
}
const line=(x,y,u,t,c,w=1)=>`<line x1="${x}" y1="${y}" x2="${u}" y2="${t}" stroke="${c}" stroke-width="${w}"/>`;
const label=(x,y,t,a='start')=>`<text x="${x}" y="${y}" text-anchor="${a}">${t}</text>`;
function axis(left,right,step,height){
 const tick=Math.max(step,step*Math.ceil((right-left)/(step*12)));
 const lo=tick*Math.floor(left/tick),hi=tick*Math.ceil(right/tick);
 const x=t=>164+(t-lo)*850/(hi-lo);
 let grid='';
 for(let i=0;i<=Math.round((hi-lo)/tick);i++){
   const t=lo+i*tick;
   grid+=line(x(t),28,x(t),height-30,'#dee6ed')+label(x(t),height-10,t,'middle');
 }
 return {lo,hi,x,grid};
}
const hint='指向回执点可查看输入序号、帧龄及处理耗时。';
function timeline(){
 const data=motion.map(p=>D[current(p)]),early=v('zoom')==='early',tail=v('zoom')==='tail';
 const end=Math.max(...data.map(g=>tail?g.release:g.arrivals[90]-g.arrivals[0]+g.full));
 const {x,lo,hi,grid}=early?axis(0,250,50,341):tail?axis(-150,end,50,341):axis(0,end,250,341);
 $('caption').textContent='样本 '+photos[v('block')];
 $('sub').textContent=early?'各策略从第一笔输入起算。上排短线为实际到达的输入，下排圆点为画面回执。':
   tail?'松手时刻对齐到零点。首次反馈和精确预览重合时只需一次回执。':'从首个输入开始，直至精细预览。每条轨迹的红线为该次实际松手。';
 $('symbols').innerHTML=legend([['#9aa9b6','输入'],['#305d97','正常冲印'],['#7c4fba','插值'],['#01866a','锚点'],['#f7d6bf','超过 50 ms 的间隔'],
   ...(early?[]:[['#b4384a','松手'],['#dc810e','首次反馈'],['#075953','精确预览']]),...(!early&&!tail?[['#374886','精细预览']]:[])]);
 let s=grid,cost='';
 $('frames').innerHTML=data.map((g,j)=>{
   const p=motion[j],y=66+j*67,zero=g.arrivals[tail?90:0],release=g.arrivals[90]-zero;
   let last=g.arrivals[0]-zero,back='',points='';
   const kinds=[0,0,0];
   s+=label(4,y,p+'   '+names[p])+label(4,y+19,'首帧 '+fmt(g.first)+' ms');
   for(const [i,begin,end,host,kind] of g.frames){
     const t=end-zero;
     kinds[kind]++;
     if(t-last>50&&last<hi&&t>lo){
       back+=`<rect x="${x(Math.max(last,lo))}" y="${y-10}" width="${x(Math.min(t,hi))-x(Math.max(last,lo))}" height="20" fill="#fbe4d4"/>`;
     }
     const tip=`${p} · ${routes[kind]} · 输入 ${i+1}/91　回执 ${fmt(t)} ms　帧龄 ${fmt(end-g.arrivals[i])} ms　处理 ${fmt(host)} ms　间隔 ${fmt(t-last)} ms`;
     last=t;
     if(t<lo||t>hi)continue;
     const color=['#305d97','#7c4fba','#01866a'][kind];
     points+=`<g class="point" data-policy="${p}" data-i="${i}" data-tip="${tip}">${line(x(Math.max(lo,begin-zero)),y,x(t),y,color,1.5)}<circle fill="${color}" cx="${x(t)}" cy="${y}" r="3.5"/></g>`;
   }
   s+=back+line(x(lo),y,x(hi),y,'#c3d1da');
   for(const at of g.arrivals){
     const t=at-zero;
     if(t>=lo&&t<=hi)s+=line(x(t),y-20,x(t),y-13,'#859bb0',1.5);
   }
   s+=points;
   if(early){
     s+=label(x(hi),y+23,g.early?g.early+' 次回执':'尚无回执','end');
   }else{
     const fx=x(release+g.feedback),rx=x(release+g.release);
     s+=line(x(release),y-25,x(release),y+17,'#ae394b',2);
     s+=`<g pointer-events="none"><circle cx="${fx}" cy="${y}" r="7" fill="#dc810e"/><rect x="${rx-4}" y="${y-4}" width="8" height="8" fill="#075953" stroke="white"/></g>`;
     s+=label(rx,y+23,'+'+fmt(g.release)+' ms','middle');
     if(!tail)s+=`<circle cx="${x(release+g.full)}" cy="${y}" r="5" fill="#374886"/>`;
   }
   cost+=row(p,[g.prep,String(g.anchors),...kinds.map(String),String(g.held),g.edit]);
   return row(p,[String(g.early),g.first,g.inputs+'/91',g.wait95,g.gap,g.tail_gap,g.feedback,g.release,g.full]);
 }).join('');
 $('clock').innerHTML=s;
 $('costs').innerHTML=cost;
 $('tip').textContent=hint;
}
function navigation(){
 const data=travel.map(p=>N[current(p)+v('photo')]);
 const {x,grid}=axis(0,Math.max(...data.map(z=>z.total)),100,267);
 const items=[['#59799c','打开'],['#278c7d','正常预览'],['#8071c3','精细预览'],['#acbac9','补测及收尾']];
 $('stages').innerHTML=legend(items);
 let s=grid;
 $('steps').innerHTML=data.map((d,j)=>{
   const p=travel[j],y=56+j*53,bounds=[0,d.open,d.live,d.full,d.total];
   s+=label(4,y+5,p+'   '+names[p]);
   items.forEach(([c,t],i)=>{
      const a=bounds[i],b=bounds[i+1];
      s+=`<rect x="${x(a)}" y="${y-10}" width="${Math.max(0,x(b)-x(a))}" height="20" fill="${c}"><title>${t}　${fmt(b-a)} ms</title></rect>`;
   });
   s+=label(x(d.live),y-15,fmt(d.live)+' ms','middle');
   return row(p,[d.open,d.decode,d.display,d.live,d.full,d.solve,d.total]);
 }).join('');
 $('nav').innerHTML=s;
}
function render(){overview();timeline();navigation()}
$('block').innerHTML=blocks.map(i=>`<option value="${i}">第 ${i+1} 轮 · ${photos[i]}</option>`).join('');
$('cards').onclick=e=>{const card=e.target.closest('button');if(card){$('arm').value=card.dataset.arm;render()}};
$('clock').onpointermove=e=>{$('tip').textContent=e.target.closest('[data-tip]')?.dataset.tip||hint};
$('clock').onpointerleave=()=>{$('tip').textContent=hint};
for(const k of ['arm','block','zoom','metric','source','photo'])$(k).onchange=render;
render();
</script></body></html>"""


if __name__ == "__main__":
    try:
        if len(sys.argv) != 4:
            raise ValueError()
        build(*map(Path, sys.argv[1:]))
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        raise SystemExit("expected two complete anonymous timing batches and a new HTML path") from None
