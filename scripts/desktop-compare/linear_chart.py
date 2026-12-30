"""Offline dot plots of paired trials, derived solely from numeric J641 exports."""
import csv
import json
from pathlib import Path
import sys

from instant_stats import check, number


def numeric(folder, name, keys, policies, photos, count):
    result=[]
    with (folder/("LINEAR-"+name+".csv")).open(encoding="utf8") as f:
        for row in csv.DictReader(f):
            a,p,k=(row[key] for key in ("arm","policy","photo"))
            check(all(len(v)==1 and v in labels for v,labels in zip((a,p,k),("TQR",policies,photos))),
                  "label")
            b=int(row["block"])
            check(b in range(6) and (name=="NAV" or k=="ABCCBA"[b]),"source")
            nums={key:float(row[key]) for key in keys.split()}
            check(all(number(v) for v in nums.values()),"value")
            result.append(dict(a=a,p=p,b=b,k=k,**nums))
    check(len(result)==len({(r["a"],r["p"],r["b"],r["k"]) for r in result})==count,"coverage")
    return result


def build(folder, path):
    d=numeric(folder,"DRAG","first inputs wait95 gap release full host edit total","PEGX","ABC",72)
    n=numeric(folder,"NAV","decode open live full total after_decode","NFSC","BC",144)
    with path.open("x",encoding="utf8") as file:
        file.write(HTML.replace("@@DATA@@",json.dumps([d,n],allow_nan=False,separators=(",",":"))))


HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>ClearRoll · 真实 RAW 的等待时间</title><style>
*{box-sizing:border-box}body{margin:0;background:#f2f3ef;color:#192f37;font:15px/1.6 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1230px;margin:auto;padding:38px 4vw}header,.row,.tools,.tabs{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
header,.row{justify-content:space-between}header{font:600 13px monospace;letter-spacing:1.2px;color:#416266}
h1{font-size:clamp(29px,4vw,46px);line-height:1.19;letter-spacing:-1.3px;margin:26px 0 12px}
h2{font-size:20px;margin:18px 0 12px}p,small,footer{color:#526a70}p{margin:6px 0 16px}
select,button{border:1px solid #b3c2bf;border-radius:7px;background:#fff;color:inherit;padding:8px 12px;font:inherit;cursor:pointer}
button[aria-pressed=true]{color:white;background:#105c54;border-color:#105c54}select{margin-left:7px}
.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:13px;margin-bottom:14px}
article,section{background:white;border:1px solid #d6dedb;border-radius:13px;padding:16px}
article strong{font-size:17px}.axis,.line{display:grid;grid-template-columns:82px 1fr 51px;gap:7px;align-items:center;font-size:13px}
.axis{color:#647e80;font-size:11px}.axis div{display:flex;justify-content:space-between}
.line{margin:10px 0}.track{position:relative;height:21px;background:#f4f6f4;border-radius:4px}
.track i{position:absolute;height:100%;width:1px;top:0;background:#c57645}
.track b{display:block;background:var(--color);opacity:.22;height:100%;border-radius:4px}
.track em{position:absolute;background:var(--color);transform:translateX(-50%);width:5px;height:5px;border-radius:50%}
.num{text-align:right;color:var(--color);font-weight:700;font-variant-numeric:tabular-nums}
small{display:block;font-size:13px}table{border-collapse:collapse;width:100%;white-space:nowrap;text-align:right;font-variant-numeric:tabular-nums}
td,th{border-bottom:1px solid #e3eae9;padding:8px 9px}th{color:#557078;font-size:13px}th:first-child,td:first-child{text-align:left}
.scroll{overflow-x:auto}.good{color:#0d715e}.bad{color:#994429}footer{margin-top:14px;font-size:13px}
@media(max-width:940px){.cards{grid-template-columns:1fr}.line{grid-template-columns:90px 1fr 55px}main{padding-top:22px}.tools{gap:6px}section{padding:10px}header{font-size:11px}}
</style></head><body><main>
<header><span>CLEARROLL &nbsp; / &nbsp; RESEARCH</span><span>J641 &nbsp;·&nbsp; 6 轮配对 &nbsp;·&nbsp; 165 Hz</span></header>
<h1>实拍 RAW 的等待时间</h1>
<p>三个桌面共用一个成像宿主。每个点代表一轮，浅色条和右侧数字表示中位数。可切换指标查看每一轮的差距。</p>
<div class="row"><div class="tabs"><button id="nav">首次换片</button><button id="drag">胶片曝光</button></div>
<div class="tools"><label id="pic">目标图<select id="photo"><option>B</option><option>C</option></select></label>
<label>指标<select id="metric"></select></label></div></div>
<h2 id="title"></h2><div class="cards" id="cards"></div>
<p id="explain"></p>
<section><div class="row"><h2>同轮对照</h2><label>桌面<select id="arm"><option value="T">Tauri · WebView2</option><option value="Q">Qt Quick · Vulkan</option><option value="R">Rust · wgpu</option></select></label></div>
<div class="scroll"><table id="pairs"></table></div>
<small>百分比按同图同轮相对基准的变化取中位数。负值表示耗时降低，反馈数以正值为优。最差值取六轮中最慢的一次或最少的反馈数。</small></section>
<footer>单机、同机型三张实拍。画布计到 GPU 回执，未包含显示器出光。索引和波形为匿名数值，无原片或图像内容。</footer></main>
<script>
const [D,N]=@@DATA@@;
const $=s=>document.getElementById(s),fmt=x=>x.toFixed(1),med=xs=>{const z=[...xs].sort((a,b)=>a-b);return (z[2]+z[3])/2};
const desktops=['Tauri · WebView2','Qt Quick · Vulkan','Rust · wgpu'];
const nav={live:'首帧',decode:'RAW 解码',open:'打开会话',after_decode:'首帧减解码',full:'精细预览',total:'补测完成'};
const drag={release:'松手至精确预览',inputs:'有反馈的输入数',first:'第一次反馈',host:'每帧工作中位数',wait95:'输入等待 P95',gap:'最长画面间隔',full:'松手至精细预览',edit:'编辑至导出',total:'进程总耗时'};
const names={P:'精确基准',E:'曝光复用',G:'光谱优化',X:'两项合用',N:'原生解包',F:'并行全解',S:'并行有效行',C:'预存 Bayer'};
const palette=['#516c84','#247e9a','#087361','#986026'];
let moving=false;
function render(){
 const k=$('metric').value,opts=moving?drag:nav,arms=[...'TQR'],policies=[...(moving?'PEGX':'NFSC')];
 const data=moving?D:N.filter(x=>x.k===$('photo').value);
 const limit=({release:50,live:250,inputs:81,first:33.4,gap:50})[k],unit=k==='inputs'?'次':'ms';
 const max=Math.ceil(Math.max(limit||0,...data.map(x=>x[k]))/10)*10;
 const values=(a,p)=>data.filter(x=>x.a===a&&x.p===p).sort((x,y)=>x.b-y.b).map(x=>x[k]);
 $('title').textContent=opts[k]+' · '+unit+(limit?'　橙线为目标 '+limit+' '+unit:'');
 $('explain').textContent=moving?'全部反馈均为精确冲印。每轮持续 1.5 秒，输入 91 次。工作耗时不含等待画布回执，松手耗时从最后一次输入开始。':'全解和有效行使用相同线程数。有效行仍会读取完整压缩文件。预存 Bayer 需要先导入，三张照片额外占用约 210 MiB，图中换片时间不含导入。';
 $('cards').innerHTML=arms.map((a,i)=>'<article><strong>'+desktops[i]+'</strong><div class="axis"><span></span><div><span>0</span><span>'+max+'</span></div></div>'+policies.map((p,j)=>{
 const xs=values(a,p),mid=med(xs);
 return '<div class="line" style="--color:'+palette[j]+'"><span>'+names[p]+'</span><div class="track"><b style="width:'+100*mid/max+'%"></b>'+(limit?'<i style="left:'+100*limit/max+'%"></i>':'')+xs.map((x,l)=>'<em title="第 '+(l+1)+' 轮　'+fmt(x)+' '+unit+'" style="left:'+100*x/max+'%;top:'+(l%3*6+2)+'px"></em>').join('')+'</div><span class="num">'+fmt(mid)+'</span></div>';
 }).join('')+'</article>').join('');
 const a=$('arm').value,base=values(a,policies[0]);
 $('pairs').innerHTML='<thead><tr><th>策略</th>'+Array.from({length:6},(_,i)=>'<th>'+(i+1)+' · '+(moving?'ABCCBA'[i]:$('photo').value)+'</th>').join('')+'<th>中位</th><th>最差</th><th>配对变化</th><th>较优轮数</th></tr></thead><tbody>'+policies.map((p,i)=>{
 const xs=values(a,p),sgn=k==='inputs'?1:-1,delta=xs.map((x,j)=>(x/base[j]-1)*100),pct=med(delta);
 return '<tr><td>'+names[p]+'</td>'+[...xs,med(xs),sgn===1?Math.min(...xs):Math.max(...xs)].map(x=>'<td>'+fmt(x)+'</td>').join('')+(i?'<td class="'+(pct*sgn>0?'good':'bad')+'">'+fmt(pct)+'%</td><td>'+delta.filter(d=>d*sgn>0).length+'/6</td>':'<td>基准</td><td>—</td>')+'</tr>';
 }).join('')+'</tbody>';
}
function mode(m){moving=m;$('pic').hidden=m;$('nav').setAttribute('aria-pressed',!m);$('drag').setAttribute('aria-pressed',m);
 $('metric').innerHTML=Object.entries(m?drag:nav).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join('');render()}
$('nav').onclick=()=>mode(false);$('drag').onclick=()=>mode(true);
for(const id of ['metric','arm','photo'])$(id).onchange=render;
mode(false);
</script></body></html>"""


if __name__=="__main__":
    build(*(Path(p) for p in sys.argv[1:]))
