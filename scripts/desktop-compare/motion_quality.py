"""Quantify the approximation at the physical viewport, relative to normal live."""
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image

from motion_probe import Motion, START, POST, CROP, VALUES, cfg_from, ident, check


def run(cfg, out, ref):
    check("host" in cfg,"need the experimental binary")
    out.mkdir()
    measured=[]
    with Motion(cfg,out,True) as h:
        h.acquire("A",START)
        for i in [0,9,22,34,45,56,68,78,89,90]:
            rgb=[]
            for edge in (2400,1200):
                h.update(VALUES[i],edge,True)
                f=h.view(POST,CROP,small=edge==1200)
                check(ident(h,f)==ref[f"{edge}-{i}"],"independent raster mismatch")
                blob=h.snapshot(f["slot"])
                rgba=np.frombuffer(blob,np.uint8).reshape(1280,1920,4)
                if edge==1200:
                    for y,x in [(1,0),(0,1),(1,1)]:
                        check(np.array_equal(rgba[::2,::2],rgba[y::2,x::2]),"expansion")
                rgb.append(rgba[::2,::2,:3].copy())
                h.release(f["slot"])
            delta=np.abs(rgb[0].astype(np.int16)-rgb[1])
            peak=delta.max(axis=2)
            measured.append(dict(index=i,ev=VALUES[i],mae=float(delta.mean()),
                                 p99=int(np.quantile(peak,.99,method="higher")),
                                 over8=float((peak>8).mean()),worst=int(peak.max())))
            if i==22:
                for name,img in zip(("normal","motion","delta"),[*rgb,np.minimum(delta*8,255)],strict=True):
                    Image.fromarray(img.astype(np.uint8)).save(out/(name+".png"))
        h.finish()
    (out/"quality.json").write_text(json.dumps(measured))
    print("MAE",np.median([p["mae"] for p in measured]),"max",max(p["worst"] for p in measured))


if __name__=="__main__":
    run(cfg_from(Path(sys.argv[1])),Path(sys.argv[2]).resolve(),json.loads(Path(sys.argv[3]).read_text()))
