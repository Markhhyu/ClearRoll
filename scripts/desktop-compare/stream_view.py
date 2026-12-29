"""Standalone local viewer. All displayed images are the synthetic GPU readbacks."""
from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
import sys

from PIL import Image

from stream_stats import analyze


def build(batch, oracle, output):
    raw=json.loads((batch/"complete.json").read_text())
    result=analyze(raw,json.loads(oracle.read_text()))
    result["traces"]={a:[] for a in "TQR"}
    for r in raw["rows"]:
        result["traces"][r["arm"]].append({
            k: [[v["i"],v["end"],v["age"],v["host"],v["display"]] for v in r[k]["frames"]]
            for k in ("post","film")})
    labels=[("open","原始冲印"),("geometry","调整曝光、裁切与翻转"),("post-release","冲印后曝光松手"),
            ("finish","最终精细预览"),("switch-B","换到 B · 3456 万"),("switch-C","换到 C · 4544 万"),
            ("switch-A","恢复 A 的编辑"),("rapid-A","快切回 A · 新曝光")]
    images=[]
    for label,title in labels:
        step=raw["rows"][0]["checks"][label]["seq"]
        blob=(batch/"0-T"/f"pixels-{step}.rgba").read_bytes()
        buf=BytesIO()
        Image.frombytes("RGBA",(960,640),blob).save(buf,format="PNG")
        data=b64encode(buf.getvalue()).decode("ascii")
        images.append(f'<figure><img src="data:image/png;base64,{data}" alt="{title}"><figcaption>{title}</figcaption></figure>')
    with output.open("x",encoding="utf8") as file:
        file.write(HTML.replace("@@RESULT@@",json.dumps(result)).replace("@@IMAGES@@","".join(images)))


HTML="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ClearRoll · 真实宿主交互实测</title>
<style>
*{box-sizing:border-box}body{background:#121615;color:#f5f2e9;font:15px/1.72 system-ui,"Microsoft YaHei",sans-serif;margin:0}
main{max-width:1260px;padding:42px 5vw 76px;margin:auto}header{display:flex;justify-content:space-between;letter-spacing:.16em;color:#c1bcae;font-size:13px}
h1{font-size:clamp(26px,3.7vw,46px);line-height:1.27;margin:28px 0 12px}h2{font-size:22px;margin:34px 0 8px}
p{color:#bec7c2;max-width:890px;margin:9px 0 18px}button,select{font:inherit;background:#232a28;color:inherit;border:1px solid #56645f;border-radius:6px;padding:7px 13px;cursor:pointer}
button[aria-pressed=true]{background:#ebc683;color:#17201b;border-color:#ebc683}
nav{display:flex;flex-wrap:wrap;gap:9px;align-items:center;margin:16px 0}nav label{margin-left:auto}
.board{padding:20px;background:#1c2421;border:1px solid #313835;border-radius:10px}
.line{display:grid;grid-template-columns:160px 1fr 85px;gap:14px;align-items:center;margin:16px 0}
.bar{position:relative;height:24px;background:#303835;border-radius:3px}
strong{text-align:right;font-variant-numeric:tabular-nums}small{color:#c5ccc8}
.scroll{overflow:auto}table{width:100%;white-space:nowrap;text-align:right;font-variant-numeric:tabular-nums;border-collapse:collapse}
th,td{padding:12px 8px;border-bottom:1px solid #303936}th{color:#a9b7b0;font-size:13px}th:first-child,td:first-child{text-align:left}
.legend{display:flex;gap:18px;flex-wrap:wrap}svg{width:100%;display:block;height:auto}hr{border:none;border-top:1px solid #36413e;margin:34px 0}
.images{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:13px}figure{margin:0}img{width:100%;display:block}figcaption{font-size:13px;color:#ccc6b7;margin-top:5px}
@media(max-width:700px){main{padding:25px 4vw}.images{grid-template-columns:repeat(2,minmax(0,1fr))}.line{grid-template-columns:85px 1fr 66px;gap:8px;font-size:13px}.board{padding:11px}header{font-size:10px}}
</style>
<main><header><b>CLEARROLL / RESEARCH</b><span>WINDOWS · PV2</span></header>
<h1>同一个成像宿主，三种桌面画布</h1>
<p id="lead"></p>
<div class="board"><label>比较指标　<select id="metric">
<option value="edit">打开 A 至导出 · 各步骤相加</option>
<option value="wall">打开 A 至导出 · 含检查与等待</option>
<option value="start_export_wall">进程启动至导出 · 含检查与等待</option>
<option value="ready">宿主与画布启动</option>
<option value="export">保存参数与 TIFF16</option>
<option value="post_p95">冲印后曝光 · 帧龄 P95</option>
<option value="film_p95">胶片曝光 · 帧龄 P95</option>
<option value="rapid">快切最后一次选择到完成</option>
<option value="total">全流程 · 含验证、换片与退出</option>
</select></label><div id="bars"></div><small>单位为毫秒。每个条件取 6 轮中位数。条形图每次从零开始，按所选指标的最大值缩放。</small></div>
<h2>持续拖动</h2><nav><button id="post">冲印后曝光</button><button id="film">胶片曝光</button>
<label>轮次　<select id="block"><option>1</option><option>2</option><option>3</option><option>4</option><option>5</option><option>6</option></select></label></nav>
<div class="board"><div class="legend" id="legend"></div><svg id="plot" viewBox="0 0 940 270" role="img" aria-label="每次 GPU 完成时的帧龄"></svg>
<small>横轴为拖动开始后的时间，纵轴为该帧从输入到 GPU 完成回执的时间，均为毫秒。一个点代表一帧，悬停可看分段耗时。</small></div>
<div class="scroll"><table><thead><tr><th>本轮画布</th><th>完成 / 输入</th><th>帧龄 P50</th><th>P95</th><th>最大间隔</th><th>松手等待</th><th>宿主中位</th><th>提交至回执中位</th></tr></thead><tbody id="drag"></tbody></table></div>
<p>输入按 60 Hz 独立投递。仅统计实际完成的帧龄，未开始的中间输入可合并。胶片曝光每步还要更新并读回参数。松手等待以终值的 live 帧回执为止。之后另有一次最终精细预览。</p>
<h2>三张大图顺序切换</h2>
<div class="scroll"><table><thead><tr><th>六轮中位数 · ms</th><th>B 首帧</th><th>B 精细</th><th>C 首帧</th><th>C 精细</th><th>A 恢复首帧</th><th>A 精细</th><th>快切末帧</th></tr></thead><tbody id="switches"></tbody></table></div>
<p>顺序为 B → C → A。精细时间包含首帧，扣除两帧之间额外的像素核对。快切按 80 ms 间隔投递，返回 A 时改用不同曝光，过期的解码结果不会送到画布。该实验等待已开始的请求结束。</p>
<h2>快切时间花在哪里</h2>
<div class="scroll"><table><thead><tr><th>六轮中位数 · ms</th><th>等待旧任务</th><th>到新图宿主返回</th><th>返回到画布回执</th><th>总计</th></tr></thead><tbody id="burst"></tbody></table></div>
<p>从最后一次选择开始计时。第二段包含关闭、打开、读回参数和渲染。各列单独取中位数，不能直接相加。只有最后一段直接包含新图上传及绘制。</p>
<hr><h2>从 GPU 读回的实际合成测试图</h2>
<p>第 1 轮 Tauri 的检查点。三种尺寸都经过真实 Bayer 解码、Vulkan 冲印和适屏绘制。图案用于分辨画面与几何位置，不能评判实拍画质。</p><section class="images">@@IMAGES@@</section>
<hr><small>独立研究原型 · 选择与拖动参数由测试控制器投递 · 不包含显示器或桌面合成器延迟 · 页面不联网</small></main>
<script>
const d=@@RESULT@@, $=id=>document.getElementById(id);
const arms=['T','Q','R'],names=['Tauri','Qt Quick','Rust + wgpu'],colors=['#edc780','#67d2ab','#8bb9ff'];
let mode='post';
const n=x=>x.toFixed(2);
$('lead').textContent='18 次启动 · 6 轮交错 · '+d.checks+' 张检查帧 · 最大误差 '+d.maximum+' 码值。输出为 1920×1280 共享内存帧，画布 960×640。每次使用独立的 ClearRoll 4.1.0 宿主进程。';
function row(name,xs){return '<tr><td>'+name+'</td>'+xs.map(x=>'<td>'+(typeof x==='number'?n(x):x)+'</td>').join('')+'</tr>'}
function metric(){
 const v=arms.map(a=>d.summary[a][$('metric').value]),max=Math.max(...v);
 $('bars').innerHTML=arms.map((a,i)=>'<div class="line"><b>'+names[i]+'</b><div class="bar"><div style="background:'+colors[i]+';height:100%;width:'+(100*v[i]/max)+'%"></div></div><strong>'+n(v[i])+'</strong></div>').join('');
}
function chart(m){
 mode=m;
 for(let k of ['post','film']) $(k).setAttribute('aria-pressed',m===k);
 const id=+$('block').value-1;
 const data=arms.map(a=>d.traces[a][id][m]);
 const high=Math.ceil(Math.max(...data.flat().map(p=>p[2]))/10)*10;
 const stop=Math.ceil(Math.max(...data.flat().map(p=>p[1]))/100)*100;
 const x=t=>56+t/stop*850,y=v=>230-v/high*200;
 let plot='';
 for(let i=0;i<=4;i++){
  const t=stop*i/4,v=high*i/4;
  plot+='<path d="M56 '+y(v)+'H906" stroke="#39433f"/><text x="45" y="'+(y(v)+5)+'" text-anchor="end" fill="#bbc7bd">'+v+'</text><text x="'+x(t)+'" y="257" text-anchor="middle" fill="#bbc7bd">'+Math.round(t)+'</text>';
 }
 $('legend').innerHTML=arms.map((a,i)=>'<span style="color:'+colors[i]+'">● '+names[i]+'</span>').join('');
 $('drag').innerHTML=arms.map((a,i)=>{
  const points=data[i], val=k=>d.rows[a][id][m+'_'+k];
  plot+='<polyline fill="none" stroke="'+colors[i]+'" stroke-width="1.6" points="'+points.map(p=>x(p[1])+','+y(p[2])).join(' ')+'"/>';
  for(const [idx,t,age,host,display] of points) plot+='<circle cx="'+x(t)+'" cy="'+y(age)+'" r="3.4" fill="'+colors[i]+'"><title>'+names[i]+' · 输入 '+idx+' · 帧龄 '+n(age)+' · 宿主 '+n(host)+' · 画布 '+n(display)+' ms</title></circle>';
  return row(names[i],[val('count')+'/'+(m==='post'?121:91),...['p50','p95','gap','drain','host','display'].map(val)]);
 }).join('');
 $('plot').innerHTML=plot;
}
$('burst').innerHTML=arms.map((a,i)=>row(names[i],['rapid_wait','rapid_ready','rapid_display','rapid'].map(k=>d.summary[a][k]))).join('');
$('switches').innerHTML=arms.map((a,i)=>row(names[i],['B_live','B_full','C_live','C_full','A_live','A_full','rapid'].map(k=>d.summary[a][k]))).join('');
$('post').onclick=()=>chart('post');$('film').onclick=()=>chart('film');$('block').onchange=()=>chart(mode);$('metric').onchange=metric;
metric();chart(mode);
</script></html>"""


if __name__=="__main__":
    build(*map(Path,sys.argv[1:]))
