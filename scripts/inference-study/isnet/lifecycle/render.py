"""Same-host serialized DML → full Vulkan view → full export. Synthetic by default."""
import hashlib
from pathlib import Path
import sys

from capture import clock, ms, require, stages, status, tm
from reduce_series import stats

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "engine/tools/imaging_next"))
from raw_replay import rgb_digest


def params(h, ev):
    delta = {"exposure_compensation_ev":ev}
    h.rpc("set_params", session=h.sid, delta=delta)
    actual = h.rpc("get_params",session=h.sid)[0]["params"]
    require(actual["exposure_compensation_ev"] == ev and not actual["grain_active"], "params")
    return actual


def frame(h, dims, generation):
    tag = f"full-{generation}"
    out, payload, elapsed = h.rpc("render_view",session=h.sid,tier="full",long_edge=0,
                                  format="rgba8",display="srgb",generation=generation,trace_id=tag)
    im = out["image"]
    require(out["generation"] == generation and out["trace_id"] == tag
            and out["tier"] == "full" and out["process_version"] == 2
            and out["print_cached"] is False and im["format"] == "rgba8"
            and (im["width"],im["height"]) == dims and len(payload)==4*dims[0]*dims[1],
            "view")
    return hashlib.sha256(payload).digest(), elapsed, out["timings_ms"]["render"]


def export(h, path, dims, photo, recipe):
    require(not path.exists(), "output")
    out, body, elapsed = h.rpc("export_frame", session=h.sid,path=str(path),
                                params=recipe, process_version=2, format="tiff16",
                                color_space="sRGB", source_path=str(photo), long_edge=0)
    require(not body and (out["width"], out["height"]) == dims
            and out["color_space"]=="sRGB" and out["bytes"]==path.stat().st_size
            and out["print_cached"] is False and "source" not in out["timings_ms"], "export")
    rgb, icc = rgb_digest(path,*dims)
    require(icc==hashlib.sha256((h.resources/"io/sRGB.icc").read_bytes()).hexdigest(), "icc")
    return (rgb,icc),elapsed,out["timings_ms"]["print"],out["timings_ms"]["encode_write"]


def interleave(s, h, folder, path, dims, arm, segment):
    records, reference = [], []
    with h, s.obs.watch(h, gpu=True):
        h.open(path)
        for j in range(3):
            left=clock()
            token, mask_ms = segment(h,j)
            s.identity(h)
            live=arm=="B"
            require(status(h)[1] == live, "residency")
            params(h,.125*(j+1))
            v0=clock()
            digest,preview,render=frame(h,dims,j+1)
            require(status(h)[1] == live, "during-view")
            recipe=params(h,-.125*(j+1))
            saved,total,print_ms,encode=export(h,folder/f"{j}.tif",dims,path,recipe)
            right=clock()
            require(status(h)[1] == live, "during-export")
            reference.append((token,digest,saved))
            rows=[row for row in s.obs.gpu if v0<=row[0]<=right]
            require(rows and len(s.obs.devices)==1, "device-sampling")
            records.append(dict(mask=mask_ms,preview=preview,viewRender=render,export=total,
                                exportPrint=print_ms,encode=encode,interaction=(right-left)*1000,
                                local=max(row[1] for row in rows),
                                shared=max(row[2] for row in rows if row[2] is not None),
                                peakWorkingSet=max(row[3] for row in rows)))
        require(all(len(set(col))==3 for col in zip(*reference)), "stale-frame")
    stages(h,3)
    return reference, dict(outer=ms(h.start), records=records)


def comparison(pairs):
    report={}
    for arm in "AB":
        rows=[r for p in pairs for r in p[arm]["records"]]
        report[arm]={k:stats(r[k] for r in rows) for k in rows[0]}
        report[arm]["outer"]=stats(p[arm]["outer"] for p in pairs)
    return report
