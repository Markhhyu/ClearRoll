"""Anonymous breakdown of the residual applications bucket. No process names leave the snapshot."""
from collections import defaultdict
from contextlib import contextmanager
from unittest.mock import patch
import probe19
from ladder import check

CLASSES = ("web","desktopUI","graphics","communication","media","imaging","design","development",
           "game","virtualization","capture","office","assistant","utility","other")
TERMS = (
    "chromium firefox browser zen brave opera vivaldi cef msedge webview",
    "shellexperience applicationframehost startmenu taskbar widget searchhost backgroundtaskhost runtimebroker "
    "wallpaper rainmeter webexperience lockscreen searchapp explorer powertoys windowsinternal",
    "nvidia nvcontainer nvsphelper nvbackend intelgraphics amdsoftware radeon geforce displaylink",
    "telegram qq weixin wechat tim dingding dingtalk lark feishu teams discord slack zoom voov",
    "player music video potplayer mpv vlc spotify bilibili douyin cloudmusic streaming",
    "photo clearroll lightroom photoshop captureone camera xnview darktable rawtherapee image honeyview",
    "illustrator afterfx premiere resolve blender affinity figma autocad clipstudio",
    "codex orca dsh terminal powershell pwsh vscode visualstudio pycharm idea code cursor java studio python node electron githubdesktop",
    "steam epicgame game launcher unity unreal xbox overwatch warcraft",
    "wsl vmmem vmware virtualbox hyperv emulator vmwp",
    "capture record obs64 sharex snip overlay sunshine parsec remote mstsc",
    "word excel powerpnt wps office outlook acrobat pdf onenote notion obsidian",
    "chatgpt claude openai deepseek gemini copilot ollama lmstudio",
    "service helper update utility manager tray monitor support control center driver settings panel desktop apphost",
)


def classify(name):
    base = name.lower().removesuffix(".exe")
    if base in TERMS[12].split():
        return 12
    for i,terms in enumerate(TERMS):
        if any((base==t if len(t)<=4 else t in base) for t in terms.split()):
            return i
    return len(CLASSES)-1


@contextmanager
def refined(storage):
    original, group, panel = probe19.categories, probe19.group, probe19.panel
    by_pid = {}
    queue = []

    def tagged(name,own=False):
        parent = group(name,own)
        queue.append(classify(name) if parent==13 else None)
        return parent

    def snapshot(pids):
        by_pid.clear()
        queue.clear()
        with patch.object(probe19,"group",tagged):
            groups = original(pids)
        check(len(groups)==len(queue),"snapshot")
        for pid,k in zip(groups,queue,strict=True):
            if k is not None:
                by_pid[pid] = k
        return groups

    def capture(a,b,*args):
        result,side = panel(a,b,*args)
        rows = [[0,0,0] for _ in CLASSES]
        for pid,k in by_pid.items():
            x,y = a.get(pid),b.get(pid)
            if x is not None and y is not None and (x or y):
                rows[k][0] += int(x)
                rows[k][1] += int(y)
                rows[k][2] += 1
        check([sum(c) for c in zip(*rows)]==side["detail"][13],"sum")
        storage.append(rows)
        return result,side

    with patch.object(probe19,"categories",snapshot),patch.object(probe19,"panel",capture):
        yield


def verify(log,rows):
    report = probe19.review(log,True)
    check(len(rows)==len(log["samples"]),"length")
    for parts,item in zip(rows,log["side"],strict=True):
        check(len(parts)==len(CLASSES) and all(len(r)==3 and all(
            type(x) is int and 0<=x<=2**50 for x in r) and bool(r[2])==bool(r[0] or r[1])
            for r in parts),"shape")
        check([sum(c) for c in zip(*parts)]==item["detail"][13],"sum")
    return report
