"""Render one self-contained local comparison. Only synthetic tiles and numeric data."""
from base64 import b64encode
from pathlib import Path
import json
import sys


def build(summary, chart, output):
    result = json.loads(summary.read_text())
    materials = [("50D · 2383", "vision3_50d", "2383"), ("50D · 2393", "vision3_50d", "2393"),
                 ("Portra 400 · Endura", "portra_400", "portra_endura"),
                 ("Ektar 100 · Endura", "ektar_100", "portra_endura")]
    tiles = ""
    for n in [-1, 0, 1]:
        for title, film, paper in materials:
            filename = chart / f"tile-{n}-kodak_{film}-kodak_{paper}.png"
            uri = b64encode(filename.read_bytes()).decode()
            name = f"{title}　{n:+d} EV"
            tiles += f'<figure><img src="data:image/png;base64,{uri}" alt="{name}"><figcaption>{name}</figcaption></figure>'
    result_json = json.dumps(result, ensure_ascii=True).replace("<", "\\u003c")
    with output.open("x", encoding="utf8") as fp:
        fp.write(PAGE.replace("%%DATA%%", result_json).replace("%%TILES%%", tiles))


PAGE = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ClearRoll · 桌面画布对照</title>
<style>
*{box-sizing:border-box} body{margin:0;background:#151716;color:#f3f0e8;font:15px/1.7 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1210px;margin:auto;padding:4vw}header{display:flex;align-items:center;justify-content:space-between;color:#ccc6b7;letter-spacing:.15em}
h1{font-size:clamp(27px,4vw,48px);line-height:1.25;margin:24px 0 12px}h2{margin:34px 0 8px;font-size:22px}
p{max-width:850px;color:#bdbfb9;margin:8px 0 20px}small{color:#bdbfb9}hr{border:0;border-top:1px solid #424842;margin:34px 0}
button,select{font:inherit;padding:7px 14px;border:1px solid #555d56;background:#1e2421;color:inherit;border-radius:6px;cursor:pointer}
button[aria-pressed=true]{background:#e4c180;color:#211d15;border-color:#e4c180}
nav{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:24px}nav select{margin-left:auto}
.line{display:grid;grid-template-columns:175px 1fr 110px;gap:14px;align-items:center;margin:15px 0;font-variant-numeric:tabular-nums}
.track{height:26px;background:#222a27;border-radius:3px}.fill{height:100%;border-radius:3px}
table{width:100%;border-collapse:collapse;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
td,th{padding:10px 8px;border-bottom:1px solid #373b37}td:first-child,th:first-child{text-align:left}th{font-size:13px;color:#bbbdb4}
.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}figure{margin:0}
img{width:100%;display:block}figcaption{font-size:13px;margin-top:4px;color:#ccc6b7}.scroll{overflow:auto}
@media(max-width:660px){.line{grid-template-columns:102px 1fr 75px;gap:8px;font-size:13px}.grid{grid-template-columns:1fr 1fr}}
</style><main>
<header><b>CLEARROLL　/　RESEARCH</b><span>WINDOWS</span></header>
<h1>三种桌面画布，同一张底图</h1>
<p id="meta"></p>
<nav><button id="a" onclick="choose('resident')">纹理常驻</button>
<button id="b" onclick="choose('upload')">每帧重建并上传</button>
<select id="metric" aria-label="对比指标" onchange="draw()">
<option value="p95">P95 · 毫秒</option><option value="p50">中位数 · 毫秒</option><option value="first">启动至首次 GPU 完成 · 毫秒</option>
<option value="private">进程组私有内存 · MiB</option></select></nav>
<section id="bars"></section>
<div class="scroll"><table><thead><tr><th>画布</th><th>P50 ms</th><th>P95 ms</th><th>最慢 ms</th><th>超过 50 ms</th><th>首帧 ms</th><th>私有 MiB</th></tr></thead><tbody id="grid"></tbody></table></div>
<p>每个条件独立启动 6 次，每次预热 4 帧再测 48 次。表中 P50、P95、首帧和私有内存取 6 轮中位数，最慢帧和事件数覆盖全部 288 次。内存在结束前对进程树采样，含 WebView2 子进程。单独追加的 Tauri 传帧组复用了产品的帧传输模块，未包含完整宿主渲染。</p>
<h2>逐轮 P95</h2><div class="scroll"><table><thead><tr><th>画布</th><th>01</th><th>02</th><th>03</th><th>04</th><th>05</th><th>06</th></tr></thead><tbody id="rounds"></tbody></table></div>
<p>同时变化的是采样位置与对比度。每次等 GPU 完成回执后再发送下一次操作。测量包含命令传递、GPU 提交、等待与应用回执，不含合成器显示、RAW 解码或重新冲印，无法直接换算成连续拖动帧率。检查帧在同一步重绘读回，未采集其他窗口。</p>
<hr><h2>同一张合成图的 12 种冲印结果</h2>
<p>使用已安装的原生 Vulkan 宿主，固定其他设置，以 −1、0、+1 EV 比较四种材料组合。测试图包含数字灰阶、细节和两个色块。小图供比较处理变化，不代表真实肤色、胶片色准或实际人物照片。</p>
<section class="grid">%%TILES%%</section>
<hr><small>本地独立报告 · 页面无联网请求 · 仅供本轮原型对比</small></main>
<script>
const d=%%DATA%%, by=id=>document.getElementById(id);
const names={T:'Tauri / WebGPU',Q:'Qt Quick / Vulkan',R:'Rust / wgpu',X:'Tauri 加传帧'};
const colors={T:'#d8b16c',Q:'#68c1a0',R:'#91b9e6',X:'#b0a1c9'};
let mode='resident';
by('meta').textContent=d.hz+' Hz · '+d.runs+' 次启动 · '+d.steps+' 次调整 · '+d.checked+' 帧全画面检查 · RGB 最大偏差 '+d.maximum+' 码值。输入 1920×1280，画布 960×640，三套原型使用同一份 50D + 2383 输出。';
function choose(m){mode=m;by('a').setAttribute('aria-pressed',m==='resident');by('b').setAttribute('aria-pressed',m==='upload');draw()}
function draw(){
const k=by('metric').value, unit=k==='private'?' MiB':' ms';
const values=(mode==='resident'?['T','Q','R']:['T','Q','R','X']).map(a=>[a,d.groups[a==='X'?'transfer-T':mode+'-'+a]]);
let peak=Math.max(...values.map(([,v])=>v[k]));
by('bars').innerHTML=values.map(([a,v])=>'<div class="line"><b>'+names[a]+'</b><div class="track"><div class="fill" style="width:'+100*v[k]/peak+'%;background:'+colors[a]+'"></div></div><strong>'+v[k].toFixed(2)+unit+'</strong></div>').join('');
for (let id of ['grid','rounds']) by(id).innerHTML=values.map(([a,v])=>'<tr><td>'+names[a]+'</td>'+(id==='grid'?[v.p50,v.p95,v.peak,v.stalls,v.first,v.private]:v.p95s).map((x,i)=>'<td>'+(id==='grid'&&i===3?x:x.toFixed(2))+'</td>').join('')+'</tr>').join('');
}
choose(mode);
</script></html>"""


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
