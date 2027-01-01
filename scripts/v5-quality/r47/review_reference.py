"""Independent synthetic controls, R47P-RV1. Takes no inputs from the user's library."""
import numpy as np

import reference as ref


fail = []
def check(name, ok):
    if not ok:
        fail.append(name)
    print(name, "PASS" if ok else "FAIL", flush=True)

# The transformed coordinate, not the interpolated average, decides support.
p = np.full((5, 5), .12)
p[1, 2] = .901
p[3, 3] = .0059
z = np.array([1+1j, 1.001+1j, 2.999+2.01j, 4+4j, 4.01+4j, -1e-4+1j])
b, m = ref.warp(p, z)
check("positive weights only", m.tolist() == [True,False,False,True,False,False])
check("invalid donor even when weighted value passes", .006 < b[1] < .90 and not m[1])

# 12 held, 9 inliers. Losing one inlier keeps >=8 but violates 75%.
def controls(count, delta):
    rows = []
    for i in range(count):
        x, y = 112+191*(i%4), 107+199*(i//4)
        rows.append(((i%4>=2, i//4>=1), complex(x,y)+delta, 0j, (y,x)))
    return rows
fit = controls(12, .5+0j)
held = controls(12, .5j)
def judge(displacements):
    rows = [(q,z,d,rc) for (q,z,v,rc),d in zip(held,displacements,strict=True)]
    return ref.geometry(fit,rows)[0]
check("75 percent inclusive", judge([0j]*8+[.25j]+[1j]*3) == "pass")
check("75 percent denominator", judge([0j]*8+[1j]*4) == "holdout")
check("held median independent", judge([.151j]*12) == "holdout")
check("held median boundary", judge([.15j]*12) == "pass")
check("fit insufficient quadrants",
      ref.geometry([((False,i%2),z,d,rc) for i,(q,z,d,rc) in enumerate(fit)],held)[0] == "fit")
try:
    ref.geometry(fit,held[:-1]+[held[0]])
except ValueError:
    dup = True
else:
    dup = False
check("duplicate centre",dup)

# A textured, neutral, nonperiodic calibration tile. Brightness support count 32 exactly.
rng = np.random.default_rng(473027)
a = np.repeat(rng.uniform(.07,.174,(96,96,1)),4,axis=2)
a[42:46,43:51,:] = [1.,.45,.40,.36]
s = a/8
s[42:46,43:51,0] = 1.08/8
valid = np.ones_like(a, dtype=bool)
def row(large=a,small=s,v=valid):
    return ref.tile(large,small,v,8.,np.ones(4))
pos = row()
print("tile positive",pos)
check("local positive", all(pos.values()))
for label, k, value in (("only 31",0,1.01/8),("wrong visible G",1,.55/8),
                        ("wrong visible B",3,.5/8)):
    t = s.copy()
    t[42,43,k] = value
    check(label,not row(small=t)["highlight"])
v=valid.copy()
v[42,43,2]=False
check("bad support phase",not row(v=v)["highlight"])
t=a.copy()
t[42:46,43:51]=1.
u=s.copy()
u[42:46,43:51]=1.08/8
check("fully clipped",not row(t,u)["highlight"])
v=valid.copy()
for k in range(4):
    v[:,k*24:k*24+24,k]=False
check("no common footprint",not row(v=v)["stable"])
for label,mult in (("colour cancellation",[.05,0.,0.,-.05]),("gain mismatch",[.12]*4)):
    u=s*2**np.array(mult)
    check(label,not row(small=u)["stable"])
u=s.copy()
u[5:26,:,3]*=2**.32
check("p90 hidden single channel",not row(small=u)["stable"])
t=np.full_like(a,.175)
check("flat cannot qualify",not row(t,t/8)["stable"])

# Dark colour and gradient guards must be local, not inferred from the rest of the chart.
d=np.repeat(rng.uniform(.22,.40,(96,96,1)),4,axis=2)
d[25:71,25:71]=np.repeat(rng.uniform(.065,.165,(46,46,1)),4,axis=2)
u=d/8
check("mixed positive",row(d,u)["dark"])
w=u.copy()
w[25:71,25:71,0]=(.23-d[25:71,25:71,0])/8
check("red-only reversed dark",not row(d,w)["dark"])
w=u.copy()
w[25:71,25:71,0]*=2**.13
check("local red EV",not row(d,w)["dark"])

# Complete synthetic grid. Distinct fit and control green textures, true x+3,y-2.
g=rng.uniform(.065,.175,(192,192)).astype("f4")
L=np.stack([g,.91*g+.011, .83*g+.020, .95*g+.007])
L[0,88:100,88:100]=1.
S=L/8
S[0,88:100,88:100]=1.1/8
L=np.tile(L,(1,6,8))
S=np.tile(np.roll(S,(-2,3),axis=(1,2)),(1,6,8))
offsets=np.array([[0.,0.],[0.,.5],[.5,0.],[.5,.5]])
def screen(sh=S,offsets=offsets,gain=8.):
    return ref.screen(L,sh,offsets,gain,np.ones(4))
run = screen()
print("grid",run)
check("grid positive", run["reason"]=="provisional" and run["bright"] and run["shadow"])
check("A/A same",screen()==run)
for i,kw in enumerate([dict(gain=1.),dict(offsets=offsets[[1,0,2,3]])]):
    try:
        inv=screen(**kw)
    except ValueError:
        bad=True
    else:
        bad=not (inv["bright"] or inv["shadow"])
    check(("same shutter","physically impossible CFA")[i],bad)
moving=S.copy()
moving[2]=np.roll(S[2],2,axis=1)
r=screen(sh=moving)
check("G2 shifted independently",r["reason"]=="holdout" and not r["bright"] and not r["shadow"])
# Ambiguity: repeated 8x8 random texture has many plausible displacement peaks.
rep=np.tile(rng.uniform(.065,.175,(8,8)),(24,24))
check("period ambiguity",ref.match(rep[48:144,48:144],rep/8,8.) is None)
if fail:
    raise SystemExit("FAILED "+str(fail))
print("R47P-RV1 OK")
