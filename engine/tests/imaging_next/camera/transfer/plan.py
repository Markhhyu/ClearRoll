"""Inputs and independent expected bindings. Never derive the answer from the matcher."""
from dataclasses import dataclass, replace

M, R = "sony_a7m4", "sony_a7r2"
ME, RE = "Sony A7 IV", "Sony ILCE-7RM2"
FIELDS = {"a":("Sony","A7 IV"), "r":("Sony","ILCE-7RM2"), "blank":("",""),
          "collision":("Sony A7","IV"), "partial":("","ILCE-7M4")}
EV = {"a":.25, "r":-.5, "blank":.75, "collision":-.25, "partial":0.}


@dataclass(frozen=True)
class Expect:
    photo: str
    revision: str
    policy: str
    mode: str
    make: str
    model: str
    hint: str
    id: str
    half: bool
    ev: float
    short: bool = False


def cases():
    rows = []
    pending = {}

    def emit(wire,state,expect=None):
        rows.append((wire,state,expect))

    def start(photo,identity,*,policy="pair-v1",mode="auto",hint=None,legacy_hint="",
              job=None,short=False,fail=None,wrong=False):
        params = dict(film_stock="kodak_vision3_50d",print_stock="kodak_2393",
                      exposure_compensation_ev=EV[photo],auto_exposure=False)
        if mode is not None:
            params["camera_ssf_profile"] = mode
        if hint is not None:
            params["camera_model_hint"] = hint
        rev = photo+":1"
        req = dict(photo=photo,version="1",revision=rev,params=params,short=short)
        if policy != "legacy":
            req["policy"] = policy
        make,model = FIELDS[photo]
        dec = dict(revision="wrong:1" if wrong else rev,make=make,model=model,half=not job)
        wire = dict(op="queue" if job else "open",request=req,decoded=dec)
        fields = (make,model) if policy == "pair-v1" else ("","")
        expected = Expect(photo,rev,policy,mode or "off",*fields,legacy_hint,identity,
                          not job,EV[photo],short)
        if job:
            wire["job"] = job
            pending[job] = (fail or "exported",None if fail else expected)
            emit(wire,"queued")
        else:
            emit(wire,fail or "installed",None if fail else expected)
        return expected

    def upgrade(x,fail=None):
        emit(dict(op="upgrade",photo=x.photo,revision=x.revision),fail or "same-handle",
             None if fail else replace(x,half=False))

    def renew(x,identity,*,fields=None,version="1",fail=None,override=False):
        rev = x.photo+":"+version
        req = dict(photo=x.photo,revision=rev,version=version)
        if override:
            req["policy"] = "pair-v1"
        m,d = FIELDS[fields or x.photo]
        dec = dict(revision=rev,make=m,model=d,half=False)
        pair = (m,d) if x.policy != "legacy" else ("","")
        expected = replace(x,make=pair[0],model=pair[1],revision=rev,hint="",id=identity,half=False)
        emit(dict(op="renew",request=req,decoded=dec),fail or "installed",None if fail else expected)
        return expected

    def export(job):
        emit(dict(op="export",job=job),*pending.pop(job))

    # Same source on all four routes, stale private keys and unrelated foreground.
    for photo,identity,stale in (("a",M,RE),("r",R,ME),("blank","",RE),
                                 ("collision","",RE),("partial","",ME)):
        x = start(photo,identity,hint=stale)
        upgrade(x)
        renew(x,identity)
        start(photo,identity,hint=stale,job=photo)
    # Foreground A, jobs in a different order. Include one mismatched decode.
    x = start("a",M,hint=RE)
    start("a","",job="wrong",wrong=True,fail="wrong-source")
    for job in ("blank","r","wrong","a","partial","collision"):
        export(job)
    upgrade(x)

    # Reuse one photo slot. A rejected replacement must preserve the half-size handle.
    x = start("a",M)
    upgrade(replace(x,revision="a:0"),"wrong-source")
    upgrade(replace(x,photo="r",revision="r:1"),"wrong-source")
    renew(x,"",override=True,fail="override")
    start("r","",mode="not-a-camera",fail="invalid-params")
    start("a","",policy="pair-v2",fail="invalid-policy")
    start("r","",hint=9,fail="invalid-hint")
    upgrade(x)
    upgrade(x,"already-full")
    y = renew(x,R,fields="r",version="2")
    y = renew(y,"",fields="blank",version="3")
    renew(y,M,fields="a",version="4")

    # Protocol absent: reproduce the old semantics, including the stale-key hazards.
    for photo,identity,legacy in (("a",M,ME),("collision",M,ME),("r",R,RE),("blank","","")):
        x = start(photo,identity,policy="legacy",legacy_hint=legacy)
        upgrade(x)
        renew(x,"")
        start(photo,"",policy="legacy",job="old")
        export("old")
    start("blank",R,policy="legacy",hint=RE,legacy_hint=RE)
    start("a",M,policy="legacy",hint=RE,legacy_hint=ME)
    start("a",R,policy="legacy",hint=RE,legacy_hint=RE,job="stale")
    start("blank","",hint=RE)
    export("stale")

    # Explicit modes always win. No saved policy means no implicit migration.
    for policy in ("pair-v1","legacy"):
        for mode,identity in (("off",""),(R,R)):
            legacy = ME if policy == "legacy" else ""
            x = start("a",identity,mode=mode,policy=policy,hint=RE,legacy_hint=legacy)
            upgrade(x)
            renew(x,identity)
            start("a",identity,mode=mode,policy=policy,job="manual")
            export("manual")
    start("a","",mode=None,hint=RE)
    start("r","",mode=None,policy="legacy",legacy_hint=RE)
    start("r",R,short=True)
    start("a",M,job="short",short=True)
    start("a","",mode="off",short=True)
    export("short")
    start("blank","",mode="not-a-camera",job="invalid",fail="invalid-params")
    export("invalid")
    assert not pending
    return rows
