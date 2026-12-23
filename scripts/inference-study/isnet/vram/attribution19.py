"""Bounded same-snapshot evidence for anomalous physical node totals.

Transient joins use the existing enumeration. Only anonymous counters survive.
Never use these observations to admit a host or assign engine ownership.
"""
from collections import defaultdict
from contextlib import contextmanager
from unittest.mock import patch

from ladder import check
import probe19
import ranks19


# Generic executable stems only. No discovery by path, command line or window.
CLASSES = ("unknown", "systemUI", "web", "development", "assistant", "image",
           "media", "virtualization", "communications", "game", "graphics",
           "systemService", "remote", "runtime", "console", "cloud")
TERMS = (
    "sihost dwm csrss applicationframehost textinputhost taskhostw shellexperiencehost "
    "startmenuexperiencehost widget widgets windowmanager displayfusion powertoys lockapp",
    "brave chromium cefclient browser chrome edge firefox webview vivaldi floorp waterfox opera",
    "devenv rider jetbrains codebuddy trae windsurf antigravity codex cursor zed studio gitkraken",
    "llama llama-server llm vllm ollama copilot qwen msty gpt claude aider gemini cherry "
    "deepseek doubao chatbox comfyui kobold jan lmstudio openai chatgpt orca",
    "lightroom photoshop illustrator rawtherapee captureone darktable luminar affinity "
    "dngconverter gimp krita davinci blender adobe acrobat snipaste pixpin",
    "potplayermini vlc mpv bilibili capcut ffmpeg spotify cloudmusic music player camera video",
    "vmware virtualbox vmmem docker wsl hyperv sandbox emulator ldplayer bluestacks nox",
    "wechat weixin telegram zoom teams slack office word excel powerpoint wps feishu wxwork "
    "dingding tencent discord qq lark notions calendar outlook",
    "unity unreal launcher steam epic gaming xbox battle.net minecraft gameclient genshin",
    "nvidia nvcontainer nvsphelper geforce radeon amd intel graphics wallpaper rainmeter "
    "lively overlay rtss afterburner obs64 displaylink",
    "system registry wininit winlogon services svchost lsass fontdrvhost spoolsv msmpeng "
    "audiodg ctfmon smss memorycompression taskmgr searchindexer rundll32 dllhost",
    "anydesk rustdesk todesk parsec mstsc sunshine moonlight teamviewer remote vncviewer",
    "python pythonw java javaw node electron dotnet msbuild perl ruby runtimebroker",
    "powershell pwsh cmd bash alacritty windowsterminal openconsole conhost wezterm",
    "onedrive dropbox icloud baidunetdisk googledrive sync sharepoint drivefs",
)


def category(name):
    stem = name.lower().removesuffix(".exe")
    for idx,choices in enumerate(TERMS,1):
        if any(stem==key if len(key)<=3 else key in stem for key in choices.split()):
            return idx
    return 0


def anomalies(a,b,use,ticks,old,seconds,classify,large_groups,incomplete):
    large = [[0,0,0] for _ in CLASSES]
    ids = []
    for pid,k in large_groups.items():
        x,y = a.get(pid),b.get(pid)
        if x is not None and y is not None and x>=1024*2**20:
            ranks19.entry(large,k,x,y)
            ids.append(pid)
    # Use the original order of summation and tie break, before rounding.
    rates = defaultdict(lambda:[0.]*len(probe19.NAMES))
    running = defaultdict(float)
    kinds, rows = {}, defaultdict(dict)
    for key in use.keys() | ticks.keys() | old.keys():
        _,node,kind,pid = key
        u,t,v = use.get(key),ticks.get(key),old.get(key)
        if u is None or t is None or v is None or t<v:
            continue
        check(pid not in rows[node] and kinds.setdefault(node,kind)==kind,"instance")
        rates[node][classify(pid)] += u
        delta = (t-v)/100000/seconds
        running[node] += delta
        rows[node][pid] = int(u>100)+2*int(delta>100)
    totals = {node:sum(groups) for node,groups in rates.items()}
    out = []
    for node,rate in totals.items():
        if max(rate,running[node])<=100:
            continue
        kind = kinds[node]
        winner = max((n for n in rates if kinds[n]==kind),key=lambda n:(totals[n],-n))
        values = list(rows[node].values())
        link = "unknown"
        if not incomplete and len(ids)==1:
            link = ("normal","rate","ticks","both","absent")[rows[node].get(ids[0],4)]
        out.append(dict(kind=kind,winner=node==winner,count=len(values),rate=rate,
                        ticks=running[node],over=[values.count(k) for k in (1,2,3)],link=link))
    return dict(large=large,nodes=out)


@contextmanager
def attribution(extra):
    """Enter outside ranked and refined. Never persist group lookup keys."""
    snapshot, panel = ranks19.snapshot,probe19.panel
    residual, missing = {}, []

    def annotate(targets,bins):
        original = probe19.group
        tags = []

        def classify(name,own=False):
            tags.append(category(name))
            return original(name,own)

        with patch.object(probe19,"group",classify):
            groups = snapshot(targets,bins)
        residual.clear()
        residual.update((pid,k) for pid,k in zip(groups,tags,strict=True) if pid in bins)
        missing[:] = [bool(targets-groups.keys())]
        return groups

    def collect(a,b,use,ticks,old,seconds,classify):
        result,side = panel(a,b,use,ticks,old,seconds,classify)
        try:
            meta = anomalies(a,b,use,ticks,old,seconds,classify,residual,
                             result["missing"] or missing[0])
            check(len(meta["nodes"])==side["invalidNodes"],"node count")
            extra.append(meta)
            return result,side
        finally:
            residual.clear()
            missing.clear()

    with patch.object(ranks19,"snapshot",annotate),patch.object(probe19,"panel",collect):
        yield
