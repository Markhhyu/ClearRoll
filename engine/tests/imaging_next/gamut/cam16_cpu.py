"""FP64 hypotheses from spk_cam16ucs_body.glsl. No kernel-internal observations."""

import numpy as np


def hue_step(h, chromatic):
    valid = chromatic[:, 1:] & chromatic[:, :-1]
    d = (np.diff(h, axis=1)+np.pi) % (2*np.pi)-np.pi
    return np.where(valid, d, np.nan)


def forward(rgb, to_xyz, k):
    """Read the signed CAM16 response, prior to lightness and gamut compression."""
    fl, nbb, ncb, n, z, aw, c, nc = k[:8]
    xyz100 = (rgb @ to_xyz.T)*100
    cat = np.array([[.401288, .650173, -.051461], [-.250268, 1.204414, .045854],
                    [-.002079, .048952, .953127]])
    cone = (xyz100 @ cat.T)*k[19:]
    f = (fl*np.abs(cone)/100)**.42
    response = 400*np.sign(cone)*f/(27.13+f)+.1
    r, g, b = np.moveaxis(response, -1, 0)
    a, bb = r-12*g/11+b/11, (r+g-2*b)/9
    h = np.arctan2(bb, a)
    et = .25*(np.cos(h+2)+3.8)
    A = (2*r+g+b/20-.305)*nbb
    J = 100*np.sign(A/aw)*np.abs(A/aw)**(c*z)
    den = r+g+21*b/20
    num = 50000/13*nc*ncb*et*np.sqrt(a*a+bb*bb)
    t = np.divide(num, den, out=np.zeros_like(num), where=den != 0)
    C = np.maximum(t, 0)**.9*np.sqrt(np.abs(J)/100)*(1.64-.29**n)**.73
    Mp = np.log(1+.0228*C*fl**.25)/.0228
    Jp_before = 1.7*J/(1+.007*J)
    chromatic = (C > 0) & ((a != 0) | (bb != 0))
    return dict(xyz100=xyz100, cone=cone, response=response, a=a, bb=bb, h=h, et=et,
                A=A, J=J, den=den, t=t, C=C, Mp=Mp, Jp_before=Jp_before, chromatic=chromatic)


def shoulder(x, threshold, limit, power):
    u = np.maximum(x-threshold, 0)/(limit-threshold)
    y = u/(1+u**power)**(1/power)
    return np.where(x > threshold, threshold+(limit-threshold)*y, x)


def lookup(Jp, h, k, grid):
    """One clamped lightness axis and one circular hue axis, row-major."""
    L = np.clip(Jp, k[8], k[9])
    li = (L-k[8])/(k[9]-k[8])*63
    l0 = np.clip(np.floor(li).astype("i4"), 0, 62)
    lf = li-l0
    hi = (h-k[10])/k[11]
    h0 = np.floor(hi).astype("i4") % 720
    h1 = (h0+1) % 720
    hf = hi-np.floor(hi)
    c00, c01 = grid[l0, h0], grid[l0, h1]
    c10, c11 = grid[l0+1, h0], grid[l0+1, h1]
    Cmax = (1-lf)*((1-hf)*c00+hf*c01)+lf*((1-hf)*c10+hf*c11)
    return dict(L=L, l0=l0, lf=lf, h0=h0, h1=h1, hf=hf, c00=c00, c01=c01, c10=c10,
                c11=c11, Cmax=Cmax, safe=np.maximum(Cmax, 1e-9))


def replay(rgb, to_xyz, to_rgb, k, grid):
    """Operate on uploaded FP32 values promoted to FP64, never on requested settings."""
    out = forward(rgb, to_xyz, k)
    Jp = shoulder(out["Jp_before"]/k[18], *k[15:18])*k[18]
    out.update(lookup(Jp, out["h"], k, grid))
    d = out["Mp"]/out["safe"]
    d_new = shoulder(d, *k[12:15])
    Mp_new = d_new*out["safe"]
    fl, nbb, ncb, n, z, aw, c, nc = k[:8]
    C_new = (np.exp(.0228*Mp_new)-1)/.0228/fl**.25
    J_new = Jp/(1.7-.007*Jp)
    A2 = aw*np.sign(J_new)*(np.abs(J_new)/100)**(1/(c*z))
    sq = np.sqrt(np.abs(J_new)/100)
    t2 = np.divide(C_new, sq*(1.64-.29**n)**.73, out=np.zeros_like(sq),
                   where=(sq > 0) & (C_new > 0))**(1/.9)
    ca, sa = np.cos(out["h"]), np.sin(out["h"])
    p2, p3 = A2/nbb+.305, 21/20
    p1 = np.divide(50000/13*nc*ncb*out["et"], t2, out=np.zeros_like(t2), where=t2 != 0)
    use_sin = np.abs(sa) >= np.abs(ca)
    axis = np.where(use_sin, sa, ca)
    ratio = np.where(use_sin, ca, sa)/axis
    denom = p1/axis + np.where(use_sin, (2+p3)*(220/1403)*ratio-27/1403+p3*(6300/1403),
                              (2+p3)*(220/1403)-(27/1403-p3*(6300/1403))*ratio)
    principal = np.divide(p2*(2+p3)*(460/1403), denom,
                          out=np.zeros_like(t2), where=t2 != 0)
    a2 = np.where(use_sin, principal*ratio, principal)
    b2 = np.where(use_sin, principal, principal*ratio)
    inverse_response = np.stack([460*p2+451*a2+288*b2, 460*p2-891*a2-261*b2,
                                 460*p2-220*a2-6300*b2], axis=-1)/1403
    vm = inverse_response-.1
    base = np.divide(27.13*np.abs(vm), 400-np.abs(vm), out=np.zeros_like(vm),
                     where=np.abs(vm) < 400)
    inverse_cone = 100/fl*np.sign(vm)*base**(1/.42)/k[19:]
    inverse_cat = np.array([[1.86206786, -1.01125463, .14918677],
                            [.38752654, .62144744, -.00897398],
                            [-.01584150, -.03412294, 1.04996444]])
    xyz = (inverse_cone @ inverse_cat.T)/100
    out.update(Jp=Jp, d=d, d_new=d_new, Mp_new=Mp_new, C_new=C_new, J_new=J_new, t2=t2,
               use_sin=use_sin, inverse_active=t2 != 0, inverse_den=denom, a2=a2, b2=b2,
               inverse_response=inverse_response, inverse_cone=inverse_cone, xyz=xyz,
               predicted=xyz @ to_rgb.T)
    return out
