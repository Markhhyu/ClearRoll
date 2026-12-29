"""Secondary controls only. Compare 16-bit outputs, never time a desktop from these."""
import json
from statistics import median

from linear_host import Photo, Linear, EDIT, VISIT, config, check, guarded, INPUT, POST, digest
from linear_host import raw_marks, check_path
from stream_host import CAP
from motion_host import Motion

POINTS = (0,1,8,16,22,34,42,46,52,60,64,69,73,79,88,90)


class Stamped(Linear):
    def launch(self, resources, env):
        for name in list(env):
            if name.startswith(("SPEKTRAFILM_", "SPK_", "CLEARROLL_P527_", "CLEARROLL_K916_",
                                "CLEARROLL_J641_")):
                del env[name]
        env.update(SPEKTRAFILM_NODE_TIMINGS="1",CLEARROLL_P527_PRINT="1")
        if self.arm in "EX":
            env["CLEARROLL_J641_EV"]="1"
        if self.arm in "GX":
            env["CLEARROLL_J641_GPU"]="1"
        return Motion.launch(self, resources, env)


def grab(h,tier="live",plain=False):
    h.n += 1
    request=dict(session=h.session,process_version=2,generation=h.n,tier=tier,
                 format="rgba16",display="srgb",long_edge=1920,
                 geometry=h.geom[h.photo], no_film=plain,
                 adjustments=dict(enabled=True,exposure=POST))
    header,data=h.host.call("render_view",request)
    check(header.get("ok") and not data and "_shm" in header,"RGBA16 slot")
    r,lease=header["result"],header["_shm"]
    im=r["image"]
    check((r["generation"],r["process_version"],r["tier"])==(h.n,2,tier)
          and (im["width"],im["height"],im["format"],im["row_bytes"],im["color_space"])==
              (1920,1280,"rgba16",15360,"sRGB") and lease["len"]==1920*1280*8<=CAP,
          "layout")
    slot=lease["slot"]
    h.state(slot,1,3)
    h.held.add(slot)
    try:
        i=64+slot*CAP
        return digest(h.mem[i:i+lease["len"]])
    finally:
        h.release(slot)


def stamps(h):
    rows=[]
    for line in h.host.stderr:
        if not line.startswith('{"view_stage":'):
            continue
        item=json.loads(line)
        if item["view_stage"]=="tier_image":
            rows.append({})
        rows[-1][item["view_stage"]]=item["ms"]
    check(len(rows)==3*(len(POINTS)+2),"stage rows")
    result=[]
    for i,r in enumerate(rows):
        if i%(len(POINTS)+2) in (0,len(POINTS)+1):
            continue
        a,b,c,d=(r[k] for k in ("tier_image","negative","print_run","print_total"))
        check(0<=a<=b<=c<=d,"stamp order")
        result.append(dict(film=b-a,print=c-b,pack=d-c))
    return result


def main(path,out):
    cfg=config(path)
    out.mkdir()
    bank=path.parent/"inspect/bank"
    rec=[]
    for mode,policies in (("edit",EDIT),("nav",VISIT)):
        expected={}
        for a in "O"+policies:
            folder=out/a if a!="O" else out/("ref-"+mode)
            folder.mkdir()
            if a=="O":
                original=dict(cfg)
                del original["host"]
                obj=Photo(original,folder,a)
            else:
                obj=Stamped(cfg,folder,a,bank) if mode=="edit" else Linear(cfg,folder,a,bank)
            count=0
            with obj as h:
                for k in "ABC":
                    h.acquire(k)
                    def verify(name,tier="live",plain=False):
                        actual=grab(h,tier,plain)
                        if a=="O":
                            expected[k,name]=actual
                        elif expected[k,name]!=actual:
                            print("RGBA16 mismatch",k,a,name,flush=True)
                            raise ValueError()
                    verify("start")
                    count+=1
                    if mode=="edit":
                        for i in POINTS:
                            h.update(INPUT[i],2400,True)
                            verify(i)
                            count+=1
                    else:
                        verify("plain","live",True)
                        verify("plainFine","full",True)
                        count+=2
                    verify("fine","full")
                    count+=1
                h.finish()
            if a=="O":
                continue
            result=dict(policy=a,equal=count)
            if mode=="edit":
                m=check_path(obj,a)
                check(m["ev"]==(len(POINTS)*3 if a in "EX" else 0)
                      and m["gpu"]==((1+len(POINTS))*3 if a in "GX" else 0),"routes")
                rows=stamps(obj)
                result.update({k:round(median(r[k] for r in rows),3) for k in rows[0]})
            else:
                tags=raw_marks(obj.host.stderr)
                check(len(tags)==(0 if a=="N" else 3) and all(r["code"]==0 for r in tags), "tags")
            rec.append(result)
            print(result,flush=True)
    (out/"depth.json").write_text(json.dumps(rec))


if __name__=="__main__":
    guarded(main)
