"""Static five-way local viewer. Only validated outputs should be marked present."""
from html import escape

ARMS = ("pv2", "pv1", "c1", "lr", "dxo")
LABELS = ("ClearRoll PV2", "ClearRoll PV1", "Capture One", "Lightroom Classic", "DxO PhotoLab")
ROWS = {"none": "无胶片 · 相机白平衡", "recover": "无胶片 · 恢复尝试",
        "match": "无胶片 · 分版恢复尝试",
        "default": "默认风格", "film": "50D + 2383", "lift": "50D + 2383 · 恢复尝试"}
REGIONS = {"warm": "肤色候选", "detail": "发丝或细节候选", "contrast": "纹理候选",
           "light": "高光", "dark": "暗部"}


def render(present, boxes, note):
    """Only fixed names can enter relative image URLs. No scripts or remote resources."""
    if not present <= {(row, arm) for row in ROWS for arm in ARMS}:
        raise ValueError("unexpected variant")
    out = ["""<!doctype html><html lang=zh-CN><meta charset=utf-8>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'">
<title>RAW-02B · S01</title><style>
body{background:#191a1b;color:#eee;margin:2rem;font:16px/1.6 system-ui}
a{color:#f3ca8a}h2{margin-top:2.5rem;border-top:1px solid #777;padding-top:1rem}
section{display:flex;gap:16px;overflow:auto}figure{margin:0;flex:none}
img{display:block;max-width:none}p,small{color:#ccc}td,th{text-align:left;padding:.4rem 1rem}
</style><h1>RAW-02B · S01</h1>
<p>原生像素 · sRGB RGB16 · 无参考真值，不排名。浏览器请用 100% 缩放，屏幕缩放另核。
窗口按 PV2 无胶片选取，区域名称为算法候选。点击全图查看原生 PNG。</p>""",
           f"<p>{escape(note)}</p><table><tr><th>出口</th>"]
    out.extend(f"<th>{label}</th>" for label in LABELS)
    for row, title in ROWS.items():
        out.append(f"<tr><td>{title}</td>")
        for arm in ARMS:
            cell = f'<a href="{row}-{arm}-full.png">全图</a>' if (row, arm) in present else "缺测"
            out.append(f"<td>{cell}</td>")
        out.append("</tr>")
    out.append("</table>")
    for row, title in ROWS.items():
        arms = [a for a in ARMS if (row, a) in present]
        if not arms:
            continue
        out.append(f"<h2>{title}</h2>")
        for key, label in REGIONS.items():
            x, y, side = boxes[key][:3]
            if not all(type(n) is int and n >= 0 for n in (x, y, side)) or not side:
                raise ValueError("window")
            out.append(f"<h3>{label} · ({x}, {y}) · {side} × {side}</h3><section>")
            for arm in arms:
                out.append(f'<figure><figcaption>{LABELS[ARMS.index(arm)]}</figcaption>'
                           f'<img loading="lazy" alt="{arm}" src="{row}-{arm}-{key}.png"></figure>')
            out.append("</section>")
    return "\n".join(out + ["</html>"])
