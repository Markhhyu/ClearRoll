"""Synthetic-only rejected edit diagnostic. Compare the same failure with switches off and on."""
from pathlib import Path
import json
import sys
from instant_guard import cfg_from, START, POST, CROP, check, digest
from linear_guard import Linear


def attempt(cfg,folder,arm):
    folder.mkdir()
    host=Linear(cfg,folder,arm)
    host.fast=arm!="O"
    look=dict(START,auto_exposure=True,auto_exposure_method="protect_highlights")
    with host as h:
        h.acquire("A",look)
        def view():
            f=h.view(POST,CROP)
            try:
                return digest(h.snapshot(f["slot"]))
            finally:
                h.release(f["slot"])
        first=view()
        before=h.call("get_params",session=h.session)["params"]
        invalid=dict(auto_exposure=False,scene_latitude_active=True,
                     scene_latitude_highlight_room=1.,scene_latitude_shadow_room=1.,
                     scene_latitude_highlight_knee=0.,scene_latitude_shadow_knee=1.)
        bad,data=h.host.call("set_params",dict(session=h.session,delta=invalid))
        check(bad.get("ok") is False and not data,"crossed knees accepted")
        after=h.call("get_params",session=h.session)["params"]
        delta=dict(exposure_baseline_ev=1.)
        reply,data=h.host.call("set_params",dict(session=h.session,delta=delta))
        current=h.call("get_params",session=h.session)["params"]
        rendered=view() if reply.get("ok") else None
        h.finish()
    return dict(rollback=after==before,crossed_message="knee" in bad["error"]["message"],
                accepted_ev=bool(reply.get("ok")),ae=bool(current["auto_exposure"]),
                same_pixels=first==rendered if rendered else None,
                shortcut=host.host.stderr.count("A610 live EV"),
                ev_hits=host.host.stderr.count("J641 ev hit"))


if __name__=="__main__":
    cfg=cfg_from(Path(sys.argv[1]))
    out=Path(sys.argv[2]).resolve()
    out.mkdir()
    report={a:attempt(cfg,out/a,a) for a in ("O","P","both")}
    print(report)
    (out/"rejected.json").write_text(json.dumps(report))
