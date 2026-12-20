"""Synthetic-only companion to the unmodified series. No user file inputs."""
import argparse
import json
from pathlib import Path
import tempfile

import capture
from series import report_error
import transitions


def synthetic(s,scenes,task):
    import diagnose
    import identity
    devices=identity.devices()
    path,images=diagnose.baseline(s.work,scenes)
    if task=="quality":
        return diagnose.check_quality(s,devices,path,images,False)
    if task=="full":
        return diagnose.full_memory(s,devices,images)
    board,crops=capture.sheet(s.work,images)
    if task=="reclaim":
        import reclaim
        return dict(capacity=identity.capacity(devices),
                    cycles=reclaim.sample(s,devices,board,crops))
    return {a:diagnose.footprint(s,devices,board,crops,a) for a in "AB"}


def original(s,scenes):
    path,crops=capture.sheet(s.work,capture.generated(scenes))
    a,tokens=transitions.idle(s,path,crops,90)
    b,compare=transitions.idle(s,path,crops,120)
    capture.require(tokens==compare,"cross-ttl")
    return dict(default=a,desktopTimeout=b,cache=transitions.stock_cache(s,path,crops),
                errors=transitions.recovery(s,path,crops,tokens),
                process=transitions.terminate(s,path,crops,tokens[0]),
                configuration=transitions.configuration_faults(s,path,crops,tokens))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("task", choices=["original","quality","stages","full","reclaim"])
    for key in ("build","ort","scenes","output"):
        parser.add_argument(key,type=lambda x:Path(x).resolve())
    args=parser.parse_args()
    capture.tm.launch.contain()
    with args.output.open("x",encoding="utf8") as f:
        try:
            with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
                s=capture.Study(Path(tmp),args.build,args.ort,args.output.parent/"STOP")
                try:
                    if args.task=="original":
                        data=original(s,args.scenes)
                    else:
                        data=synthetic(s,args.scenes,args.task)
                    s.obs.guard()
                finally:
                    s.close()
            json.dump(data,f,allow_nan=False)
        except BaseException as exc:
            json.dump(report_error(exc),f)
            raise SystemExit(1) from None


if __name__=="__main__":
    main()
