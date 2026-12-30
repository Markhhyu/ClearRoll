"""Build the standalone research viewer from audited numeric tables and three synthetic rasters."""
from base64 import b64encode
import csv
import json
from pathlib import Path
import sys


def viewer(result, extras, images, output):
    data=json.loads((result/"metrics.json").read_text())
    data["aux"]=json.loads(extras.read_text())
    traces={}
    with (result/"traces.csv").open(newline="") as src:
        for row in csv.DictReader(src):
            code=row["arm"]+row["policy"]+row["block"]
            traces.setdefault(code,[]).append([float(row[k]) for k in ("arrival","cover","end","wait")])
    data["traces"]=traces
    content=PAGE.replace("@DATA@",json.dumps(data,allow_nan=False).replace("<","\\u003c"))
    for key in ["normal","motion","delta"]:
        png=b64encode((images/(key+".png")).read_bytes()).decode("ascii")
        content=content.replace("@"+key+"@",png)
    with output.open("x",encoding="utf8") as file:
        file.write(content)


PAGE="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ClearRoll · 胶片曝光与大图换片</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#101614;color:#f6f6ea;font:15px/1.7 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1280px;margin:auto;padding:40px 5vw 68px}header,nav,.controls{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
header{justify-content:space-between;color:#bdc9c1;letter-spacing:.18em;font-size:12px}h1{font-size:clamp(30px,4vw,48px);line-height:1.25;margin:36px 0 14px}
p,small{color:#cad2cb}h2{font-size:23px;margin:34px 0 8px}h3{font-size:16px;font-weight:550;margin-bottom:10px}
.panel,article{background:#19221f;border:1px solid #303f38;border-radius:13px;padding:20px}
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-top:20px}article{border-top:3px solid var(--c)}
strong{font-size:36px;line-height:1.6;color:var(--c);font-variant-numeric:tabular-nums}button,select{font:inherit;border:1px solid #52655e;background:#202c27;color:#f3f7f2;border-radius:7px;padding:7px 13px;cursor:pointer}
button[aria-pressed=true]{background:#d7ead5;color:#13211c}nav{gap:7px}nav span{margin-right:10px}.controls{justify-content:space-between}
svg{width:100%;display:block;margin-top:9px}#detail{min-height:30px;font-size:14px;color:#dce6de;font-variant-numeric:tabular-nums}
.scroll{overflow-x:auto}table{width:100%;white-space:nowrap;border-collapse:collapse;text-align:right;font-variant-numeric:tabular-nums}
td,th{border-bottom:1px solid #314239;padding:12px 10px}td:first-child,th:first-child{text-align:left;padding-left:0}th{font-size:13px;color:#a6b8af}
hr{border:none;border-top:1px solid #37443b;margin:30px 0}.swatches{display:flex;gap:22px;flex-wrap:wrap;margin-top:10px}
#photo{display:block;max-width:100%;width:960px;margin:18px auto 0;border-radius:7px}
@media(max-width:730px){main{padding:22px 4vw}.panel,article{padding:12px}.cards{grid-template-columns:1fr;gap:8px}strong{font-size:28px}button{padding:6px 9px;font-size:13px}h2{font-size:20px}}
</style>
<main>
<header><b>CLEARROLL  /  RESEARCH</b><span>WINDOWS · VULKAN · PV2</span></header>
<h1>胶片曝光与大图换片</h1>
<p>54 次独立运行 · 每组 6 轮交错 · 3 种窗口 × 3 种策略。以下比较同一个窗口下的宿主与调度。每张卡显示松手前已完成的画面数，时间单位为毫秒。</p>
<nav id="arms"><span>选择窗口</span><button data-id="T">Tauri</button><button data-id="Q">Qt Quick</button><button data-id="R">Rust + wgpu</button></nav>
<div class="cards" id="cards"></div>
<p>原对照采用上一轮控制器。等画质组复用曝光管线，校验设参回显，加入邻片预取和过期检查。动态预览组在此基础上降低按住时的冲印分辨率，快切时暂存当前会话。三组松手后均交付 1920 × 1280 正常预览并计算精细档。</p>
<h2>1.5 秒内，输入要等多久</h2>
<div class="panel">
<div class="controls">
<label>轮次　<select id="block" aria-label="轮次"></select></label>
<label>纵轴　<select id="metric" aria-label="纵轴"><option value="all">全部输入等待</option><option value="frame">实际完成帧的帧龄</option></select></label>
</div>
<div class="swatches" id="legend"></div>
<svg role="img" aria-label="拖动输入和终值等待曲线" viewBox="0 0 980 275" id="plot"></svg>
<div id="detail"></div>
<small>横轴为事件到达时间。三条曲线共用纵轴。每个输入都等到自身或更新的值完成，包含被合并的输入。切到帧龄时只显示真正完成的输入。鼠标悬停或点击圆点可查看详情。</small>
</div>
<h3>六轮中位数</h3><div class="scroll"><table id="motion"></table></div>
<p>松手计时从最后一个输入开始，到终值的正常 live 或随后 full 的 GPU 回执。首帧和最长空档均从第一个输入开始统计。没有测显示器扫描或桌面合成延迟。</p>
<p id="tail"></p><h2>同一批大图的不同去向</h2>
<div class="scroll"><table id="nav"></table></div>
<p>B 约 3456 万像素，无预取。预测 C 命中时仍需完成冲印。C 约 4544 万像素，精细预览时刻意错误预测 B，实际选择 A。全段含三次精细预览、预测和排空。快切按 80 ms 连选三次，从最后一次选择开始计时。回 A 会改变后期曝光，新 B 必须重新打开。</p>
<h2>正式版控件补测</h2>
<div class="scroll"><table id="product"></table></div>
<p>隔离安装版，真实滑块和两种测试桥投递各 3 轮。单槽策略只在前一张图的版本已更新后再提交最新值。该组使用正式版原宿主和自身调度，与上方原型分开计时。</p>
<h2>按住时牺牲了多少细节</h2>
<nav id="modes"><button data-id="normal">正常预览</button><button data-id="motion">动态预览</button><button data-id="delta">绝对差 × 8</button></nav>
<img id="photo" alt="同一合成色块与细节图，裁切翻转后在不同分辨率下的结果" width="960">
<p id="caption"></p>
<hr><small>离线研究报告 · 仅含生成的 Bayer DNG · 原型与正式版分开验证 · 未进行实拍验收</small>
</main>
<script>
const d=@DATA@,id=k=>document.getElementById(k),n=x=>Number(x.toFixed(2)).toString();
const names=['原对照','等画质','动态预览'],codes=['C','H','L'],colors=['#efc477','#75ddb0','#91bfff'];
let arm='T';
const columns=(target,heads,rows)=>{
 id(target).innerHTML='<thead><tr>'+heads.map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody>'+
 rows.map(r=>'<tr>'+r.map(v=>'<td>'+(typeof v==='number'?n(v):v)+'</td>').join('')+'</tr>').join('')+'</tbody>';
};
const active=(group,value)=>id(group).querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.id===value));
function plot(){
 const series=codes.map(k=>d.traces[arm+k+id('block').value].map((z,i)=>[i,...z]).filter(p=>id('metric').value==='all'||p[0]===p[2]));
 const high=Math.ceil(Math.max(...series.flat().map(z=>z[4]))/20)*20;
 const x=t=>54+t*900/1520,y=v=>234-v*215/high;
 let html='';
 for(let i=0;i<=5;i++){
  const u=i*high/5;
  html+='<path d="M54 '+y(u)+'H966" stroke="#36433b"/><text x="43" y="'+(y(u)+5)+'" text-anchor="end" fill="#c3d1c5">'+n(u)+'</text><text x="'+x(i*300)+'" y="263" text-anchor="middle" fill="#c3d1c5">'+i*300+'</text>';
 }
 series.forEach((s,i)=>{
  html+='<polyline points="'+s.map(p=>x(p[1])+','+y(p[4])).join(' ')+'" stroke="'+colors[i]+'" fill="none" stroke-width="1.7"/>';
  for(const [j,t,k,e,w] of s){
   const tip=names[i]+' · 第 '+(j+1)+' 个输入 → 第 '+(k+1)+' 个值出图 · 等待 '+n(w)+' ms · 完成于 '+n(e)+' ms';
   html+='<circle cx="'+x(t)+'" cy="'+y(w)+'" r="3.7" fill="'+colors[i]+'" data-tip="'+tip+'"/>';
  }
 });
 id('detail').textContent='每轮按 60 Hz 投递 91 个输入，包含起点与松手。';
 id('plot').innerHTML=html;
}
function show(value){
 arm=value; active('arms',arm);
 const rows=codes.map(k=>d.summary[arm+k]);
 id('cards').innerHTML=rows.map((r,i)=>'<article style="--c:'+colors[i]+'">'+names[i]+' · 按住完成<br><strong>'+n(r.held)+'</strong> 张<br>全部输入 P95　'+n(r.wait95)+' ms<br>松手至正常预览　'+n(r.release)+' ms</article>').join('');
 id('tail').textContent='动态预览在本端有 '+d.counts[arm+'L'].last_worst+' / 6 轮的最长空档发生在最后一帧。末次完成间隔中位数为 '+n(rows[2].last_gap)+' ms。';
 const table=(name,headers,keys)=>columns(name,['六轮中位数',...headers],rows.map((r,i)=>[names[i],...keys.map(k=>r[k])]));
 table('motion',['宿主','画布回执','首帧','最长空档','帧龄 P95','输入 P95','松手 live','松手 full'],['host','display','first','gap','age95','wait95','release','full']);
 table('nav',['B 首帧','C 首帧','A 首帧','顺序全段','快切回 A','快切到新 B'],['B_live','C_live','A_live','switch','BCA','CAB']);
 plot();
}
id('legend').innerHTML=names.map((v,i)=>'<span style="color:'+colors[i]+'">● '+v+'</span>').join('');
id('block').innerHTML=Array.from({length:6},(_,i)=>'<option value="'+i+'">'+(i+1)+'</option>').join('');
id('block').onchange=plot;id('metric').onchange=plot;
for(const event of ['pointerover','click']) id('plot').addEventListener(event,e=>{if(e.target.dataset.tip)id('detail').textContent=e.target.dataset.tip});
id('arms').querySelectorAll('button').forEach(b=>b.onclick=()=>show(b.dataset.id));
const median=a=>a.slice().sort((a,b)=>a-b)[Math.floor(a.length/2)];
columns('product',['投递方式','移动 / 输入','松手前渲染请求','松手前版本增量','松手 live','松手 full'],['P','D','S'].map((k,i)=>{
 const g=d.aux.pointer.filter(r=>r[1]===k);
 return [['真实指针','测试桥连续提交','测试桥单槽限流'][i],...[2,5,6,8,9].map(j=>median(g.map(r=>r[j])))];
}));
const images={normal:'@normal@',motion:'@motion@',delta:'@delta@'};
function photo(k){active('modes',k);id('photo').src='data:image/png;base64,'+images[k]}
id('modes').querySelectorAll('button').forEach(b=>b.onclick=()=>photo(b.dataset.id));
id('caption').textContent='同一曝光约 +0.78 EV，均按窗口的 960 × 640 像素取样。差异图逐通道放大 8 倍。十个曝光样本的最大单通道差为 '+Math.max(...d.aux.quality.map(q=>q[5]))+' 码值。这组差异只允许出现在拖动预览，不能据合成图评价人像观感。';
show('T');photo('normal');
</script></html>"""


if __name__=="__main__":
    viewer(*map(Path,sys.argv[1:]))
