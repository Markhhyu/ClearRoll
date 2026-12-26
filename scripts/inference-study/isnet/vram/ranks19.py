"""Within-snapshot anonymous size classes. No identifiers or ancestry exported."""
from contextlib import contextmanager
from unittest.mock import patch
from ladder import check
import probe19
import detail19

CLASSES = ("unresolved","shell","runtime","productivity","game","desktopCapture",
           "web","gpuServices","chat","photoVideo","security","system","assistant")


def family(name):
    base = name.lower().removesuffix(".exe")
    for i,words in enumerate((
            "explorer startmenuexperiencehost applicationframehost windowsterminal widgetservice",
            "python pythonw javaw node electron dotnet devenv powershell pwsh",
            "office word winword excel powerpnt wps wpp et pdf fcitx typora notepad",
            "steam epic aida unreal unity gameclient launcher battle.net xbox",
            "obs obs64 record screen capture sharex overlay wallpaper lively rainmeter sunshine parsec",
            "chrome edge firefox browser webview wechatapp msedge cef brave chromium",
            "nvcontainer nvidia nvcpl nvsp amd intel gpu rtx geforce radeonsoftware",
            "wechat weixin qq tim dingding feishu telegram discord teams slack wxwork tencent",
            "vlc mpv video photo clearroll adobe draw image 剪映 bilibili music player",
            "security defender safemon antivirus smart apc antivirusservice",
            "system systemsettings ctfmon svchost conhost runtimebroker winlogon csrss dwm audiodg "
            "fontdrvhost windowsinput searchhost sihost taskhostw taskmgr wininit ctfloader",
            "orca codex chatgpt claude openai ollama copilot deepseek gemini antigravity"
    ),1):
        if any((base==term if len(term)<=3 else term in base) for term in words.split()):
            return i
    return 0


def snapshot(pids, bins):
    """Take one transient snapshot per observation. Return only group codes."""
    import ctypes as c
    import os
    k = c.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = c.c_void_p
    h = c.c_void_p(k.CreateToolhelp32Snapshot(2,0))
    check(h.value != c.c_void_p(-1).value and c.sizeof(h)==8, "snapshot")
    groups, families, parents = {}, {}, {}
    try:
        entry = c.create_string_buffer(568)
        c.c_uint32.from_buffer(entry).value = len(entry)
        check(k.Process32FirstW(h,entry),"enumerate")
        while True:
            pid = c.c_uint32.from_buffer(entry,8).value
            name = c.wstring_at(c.addressof(entry)+44).lower()
            families[pid] = family(name)
            if pid in pids:
                groups[pid] = probe19.group(name,pid==os.getpid())
                if groups[pid]==13 and detail19.classify(name)==14:
                    parents[pid] = c.c_uint32.from_buffer(entry,32).value
            if not k.Process32NextW(h,entry):
                check(c.get_last_error()==18,"enumeration")
                for pid,parent in parents.items():
                    own = families[pid]
                    lead = families.get(parent,0) if parent not in (0,pid) else 0
                    bins[pid] = own,lead
                return groups
    finally:
        check(k.CloseHandle(h),"snapshot close")



def entry(rows,k,x,y):
    rows[k][0] += int(x)
    rows[k][1] += int(y)
    rows[k][2] += 1


@contextmanager
def ranked(storage):
    raw = probe19.panel
    current = {}

    def get(pids):
        current.clear()
        return snapshot(pids,current)

    def take(a,b,*args):
        result,side = raw(a,b,*args)
        sizes = [[0,0,0] for _ in range(5)]
        own = [[0,0,0] for _ in CLASSES]
        parent = [[0,0,0] for _ in CLASSES]
        for pid,(k,hint) in current.items():
            x,y = a.get(pid),b.get(pid)
            if x is None or y is None or not (x or y):
                continue
            entry(sizes,sum(x>=t*2**20 for t in (64,256,512,1024)),x,y)
            entry(own,k,x,y)
            entry(parent,hint,x,y)
        storage.append(dict(sizes=sizes,own=own,parent=parent))
        return result,side

    with patch.object(probe19,"categories",get),patch.object(probe19,"panel",take):
        yield


def verify(log,parts,annotations):
    report = detail19.verify(log,parts)
    for row,extra in zip(parts,annotations,strict=True):
        check(set(extra)=={"sizes","own","parent"},"schema")
        for key,groups in extra.items():
            check(len(groups)==(5 if key=="sizes" else len(CLASSES)),"counts")
            for r in groups:
                check(len(r)==3 and all(type(x)is int and 0<=x<=2**50 for x in r)
                      and bool(r[0] or r[1])==bool(r[2]),"row")
            check([sum(c) for c in zip(*groups)]==row[14],"sum")
        for (x,_,n),lo,hi in zip(extra["sizes"],(0,64,256,512,1024),(64,256,512,1024,2**30),strict=True):
            check(n==0 or lo*n*2**20<=x<hi*n*2**20,"size")
    return report
