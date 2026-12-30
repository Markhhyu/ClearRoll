"""Private fault injection. Alter a disposable copy only, never a source or cache."""
import json
import os
import struct
import subprocess
from pathlib import Path

from instant_host import config, check, guarded
from linear_host import raw_marks


def main(cfg_path, out, root):
    cfg=config(cfg_path)
    out.mkdir()
    source=Path(cfg["source"])
    build=Path(cfg["host"]).parent
    exe=out/"sensor.exe"
    src=Path(__file__).with_name("linear_sensor.cpp")
    env=dict(os.environ, TMP=str(out), TEMP=str(out))
    command=["g++","-O2","-std=c++20","-static","-fopenmp","-I"+str(root/"engine/src"),
             str(src),"-o",str(exe),"-Wl,--start-group","@CMakeFiles/clearroll-host.dir/linkLibs.rsp",
             "-Wl,--end-group"]
    subprocess.run(command,cwd=build,check=True,env=env,timeout=90)
    data=bytearray((source/"A.arw").read_bytes())
    def u32(at):
        return struct.unpack_from("<I",data,at)[0]
    def tags(at):
        n=struct.unpack_from("<H",data,at)[0]
        check(1<=n<1024,"TIFF")
        return {k:(count,value) for k,typ,count,value in
                (struct.unpack_from("<HHII",data,at+2+12*i) for i in range(n))}
    raw=tags(tags(u32(4))[330][1])
    check(raw[324][0]==raw[325][0]==140,"layout")
    p,n=(u32(raw[k][1]+139*4) for k in (324,325))
    check(n>=4096 and data[p:p+2]==bytes.fromhex("ffd8") and p+n<=len(data),"tile")
    # Premature end marker in the last quarter of the final coded tile.
    start=p+3*n//4
    data[start:p+n]=(bytes.fromhex("ffd9")*n)[:p+n-start]
    damaged=out/"tail.arw"
    with damaged.open("xb") as f:
        f.write(data)
    try:
        r=subprocess.run([exe,source,cfg_path.parent/"inspect/bank",damaged],cwd=out,env=env,
                         capture_output=True,timeout=65,text=True,errors="replace")
    finally:
        damaged.unlink()
    check(r.returncode==0 and r.stdout.endswith("OK 9 pairs\n"),"Bayer mismatch")
    m=raw_marks(r.stderr.splitlines())
    check(len(m)==11 and [v["rows"] for v in m]==[5120,4688,0,5120,4688,5120,4688,0,5120,4688,0],
          "Bayer route")
    for j in (0,1,2,5,6,7,8,9,10):
        check(m[j]["code"]==0,"unexpected fallback on valid input")
    tail={}
    for line in r.stdout.splitlines()[:3]:
        label,key,ok,equal=line.split()
        check(label=="tail" and key in ("native","parallel","active") and ok in "01" and equal in "01",
              "probe output")
        tail[key]=dict(accepted=int(ok),equal=int(equal))
    check(set(tail)=={"native","parallel","active"} and config(cfg_path)==cfg,"coverage")
    summary=dict(pairs=9,tail=tail,parallel_code=m[3]["code"],active_code=m[4]["code"])
    (out/"sensor.json").write_text(json.dumps(summary))
    print("PASS",summary)


if __name__=="__main__":
    guarded(main)
