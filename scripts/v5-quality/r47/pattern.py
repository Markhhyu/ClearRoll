"""Fixed R-47 chart. No external image, random numbers, or adaptive ROIs."""
import numpy as np

# 5 columns x 3 rows. Name, pre-clip ProPhoto RGB, relative amplitude, axis.
# 'hair' is two dark samples against two symmetric pairs of background samples.
PADS = (
    ("flat", (.02,)*3, 0, "x"),
    ("floor", (.000015,)*3, .25, "x"),
    ("black", (.001,)*3, .20, "x"),
    ("dark", (.005,)*3, .10, "x"),
    ("grey02", (.02,)*3, .05, "x"),
    ("hairX", (.014,.010,.007), .35, "x"),
    ("hairY", (.014,.010,.007), .35, "y"),
    ("warmX", (.045,.025,.0175), .05, "x"),
    ("warmY", (.045,.025,.0175), .05, "y"),
    ("grey18", (.184,)*3, .05, "x"),
    ("light", (.80,.54,.39), .05, "x"),
    ("grey75", (.75,)*3, .04, "x"),
    ("shoulder", (.945,)*3, .04, "x"),
    ("single", (1.12,.82,.65), .05, "x"),
    ("white", (1.14,)*3, .05, "x"),
)
H, W = 240, 400
BLACK, WHITE = 512, 15872
CFA = np.array([[0,1],[1,2]])


def phase(index, orthogonal=False):
    name, _, _, axis = PADS[index]
    t = np.indices((80, 80))[int((axis == "x") ^ orthogonal)] % 16
    if name.startswith("hair"):
        return np.where((t == 6) | (t == 7), -1, np.isin(t, [2,3,10,11]).astype(int))
    return np.where(t < 8, 1, -1)


def region(i, margin=16):
    y, x = 80*(i//5), 80*(i%5)
    return np.s_[y+margin:y+80-margin, x+margin:x+80-margin]


def chart():
    ideal = np.zeros((H,W,3))
    for i, (name, rgb, amp, _) in enumerate(PADS):
        p = phase(i)
        if name.startswith("hair"):
            p = np.minimum(0, p)
        ideal[region(i, 0)] = np.asarray(rgb)*(1 + p[..., None]*amp)
    y, x = np.indices((H,W))
    raw = ideal[y, x, CFA[y%2, x%2]]
    codes = np.floor(BLACK + (WHITE-BLACK)*np.clip(raw, 0, 1) + .5)
    return ideal, codes.astype("<u2")
