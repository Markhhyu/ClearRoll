"""Isolated capture extensions for the original host. Never launch a process here."""
from contextlib import contextmanager
from time import perf_counter
from unittest.mock import patch

from ladder import check
import life17


def fixtures(work, dims):
    if dims==life17.SIZE:
        return life17.fixtures(work)
    check(dims==(6000,4000),"shape")
    from PIL import Image, ImageDraw
    photos = []
    for shift in (-900,0,900):
        path = work/f"ellipse{shift}.png"
        with Image.new("RGB",dims,(30,128,198)) as image:
            ImageDraw.Draw(image).ellipse((1500+shift,500,4500+shift,3500),fill=(232,172,78))
            with path.open("xb") as out:
                image.save(out,format="PNG")
        photos.append(path)
    return photos


@contextmanager
def timings(host, records):
    """Extract already returned numeric fields. No tracing switch or RPC change."""
    import reliable11
    # The protected context installs this exit handler after instrumentation.
    rpc, exit_host = host.rpc, reliable11.host_exit
    case = {}

    def record(self, method, **kwargs):
        reply = rpc(self,method,**kwargs)
        if method in ("render_view","export_frame"):
            check(method not in case,"duplicate render")
            data = reply[0]["timings_ms"]
            fields = ("print","post","readback","total",
                      "render" if method=="render_view" else "encode_write")
            case[method] = {k:data[k] for k in fields}
        return reply

    def drain(self,*args):
        t = perf_counter()
        result = exit_host(self,*args)
        case["shutdownMs"] = (perf_counter()-t)*1000
        return result

    with patch.object(host,"rpc",record),patch.object(reliable11,"host_exit",drain):
        yield
    check(set(case)=={"render_view","export_frame","shutdownMs"},"RPC accounting")
    records.append(case)


def capture(context, guard, photos, arm, basic, native, count, dims):
    """Keep DIR-17 sequence, masks and export checks. Match the 3:2 preview at 24 MP."""
    check(dims in (life17.SIZE,(6000,4000)) and (dims==life17.SIZE or arm in "AR"),"plan")
    if dims==life17.SIZE:
        return life17.capture(context,guard,photos,arm,basic,native,count)
    # The isolated 24 MP wrapper is generated from the frozen 12 MP capture
    # with the dimensions and the expected preview height changed by the owner.
    import life18_wide
    return life18_wide.capture(context,guard,photos,arm,basic,native,count)


def wide_source(text):
    """Isolated 3:2 host driver with exactly three preview size checks adjusted."""
    for before,after,count in (("SIZE = (4000, 3000)","SIZE = (6000, 4000)",1),
                               ("(1200, 900)","(1200, 800)",1),
                               ("1200*900*8","1200*800*8",2)):
        check(text.count(before)==count,"frozen host")
        text = text.replace(before,after)
    return text
