"""Window-local W17 input. Never move the system pointer or change focus."""
import ctypes as c
from ctypes import wintypes as w
import json
import sys
import time


def drag(pid, xs, y, view):
    user = c.WinDLL("user32", use_last_error=True)
    assert user.SetProcessDpiAwarenessContext(c.c_void_p(-4))
    width, height, scale = view
    print("viewport",width,height,scale,file=sys.stderr)
    assert 1 <= scale <= 3 and len(xs) == 25 and len(set(xs)) == 25
    assert all(0 < x < width < 32768 for x in xs) and 0 < y < height < 32768
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user.GetAncestor.restype = w.HWND
    user.GetForegroundWindow.restype = w.HWND
    root = user.GetForegroundWindow()

    def belongs():
        owner = w.DWORD()
        return root and user.GetForegroundWindow() == root and user.GetWindowThreadProcessId(
            w.HWND(root),c.byref(owner)) and owner.value == pid

    assert belongs(), "dedicated desktop is not foreground"
    children = []

    @callback
    def visit(handle, _):
        cls = c.create_unicode_buffer(128)
        rc = w.RECT()
        hwnd = w.HWND(handle)
        if (user.IsWindowVisible(hwnd) and user.GetClassNameW(hwnd,cls,len(cls))
                and cls.value == "Chrome_RenderWidgetHostHWND" and user.GetClientRect(hwnd,c.byref(rc))):
            print("child",rc.right,rc.bottom,file=sys.stderr)
            if max(abs(rc.right-width*scale),abs(rc.bottom-height*scale)) <= 2:
                children.append(hwnd)
        return True

    user.EnumChildWindows(w.HWND(root),visit,0)
    assert len(children) == 1, "no unique viewport"
    child, = children

    def post(message, buttons, x):
        assert belongs() and user.GetAncestor(child,2) == root
        assert user.PostMessageW(child,message,buttons,(round(y*scale) << 16) | round(x*scale))

    post(0x200,0,xs[0])
    times = []
    for i,x in enumerate(xs):
        if i:
            time.sleep(max(0,times[-1]+.030-time.perf_counter()))
        times.append(time.perf_counter())
        post(0x200 if i else 0x201,1,x)
    time.sleep(.030)
    post(0x202,0,xs[-1])
    return [round(1000*(t-times[0]),3) for t in times]


if __name__ == "__main__":
    if not __debug__ or sys.platform != "win32":
        raise SystemExit("requires Windows with assertions")
    print(json.dumps(drag(**json.load(sys.stdin))))
