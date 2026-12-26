"""Compare only the two pinned push modules. Not a general disassembler.

The identity check is mandatory. The parser handles only the instruction/operand
forms in those two files. It does not reason about driver code generation.
"""

import hashlib
import struct
import sys
from collections import Counter
from pathlib import Path

IDENTITIES = (
    "7493e0c1d9b75406599c78b9428927ac6207e1fc8ad541a54a0664f57ae505c7",
    "4c9a41316fa2e28b30d2319a164d62367435c9c3099e1c00a3e3f7a0ecd0c281",
)


def check(ok):
    if not ok:
        raise ValueError("unexpected SPIR-V")


def data(blob):
    seq = struct.unpack(f"<{len(blob) // 4}I", blob)
    check(seq[0] == 0x07230203 and seq[4] == 0)
    rows = []
    i = 5
    while i < len(seq):
        n = seq[i] >> 16
        check(n > 0 and i + n <= len(seq))
        rows.append((seq[i] & 65535, seq[i + 1 : i + n]))
        i += n
    return seq[:3], rows


def graph(blob, trial):
    version, rows = data(blob)
    stop = next(i for i, x in enumerate(rows) if x[0] == 54)
    pre = rows[:stop]
    names = {q[0]: struct.pack(f"<{len(q) - 1}I", *q[1:]).rstrip(b"\0") for o, q in pre if o == 5}
    (output,) = [q[0] for o, q in pre if o == 71 and q[1:] == (33, 6)]
    (index,) = [i for i, n in names.items() if n == b"i"]
    check(names[output] == b"output_data" and (71, (output, 25)) in pre and (71, (output, 34, 0)) in pre)
    const = {p[1]: p[2] for o, p in pre if o == 43}
    ids = {p[1]: (o, p) for o, p in rows[stop:] if o in (61, 65, 111, 112, 128, 132)}

    def rhs(i, o):
        kind, p = ids[i]
        check(o == kind)
        return p[2:]

    def slot(ptr):
        var, member, add = rhs(ptr, 65)
        check(var == output and const[member] == 0)
        plus, channel = rhs(add, 128)
        start, scale = rhs(plus, 128)
        mul, loaded = rhs(scale, 132)
        check(const[start] == 122910 and const[mul] == 72 and rhs(loaded, 61) == (index,))
        check(const[channel] < 72)
        return const[channel]

    # Identify actual append stores. RGB stores remain ordinary roots.
    append = set()
    fields = []
    sinks = []
    for n, (o, p) in enumerate(rows):
        if o != 62 or p[0] not in ids:
            continue
        ptr = p[0]
        if ids[ptr][0] != 65 or rhs(ptr, 65)[0] != output:
            continue
        address = rhs(ptr, 65)[2]
        if ids[address][0] == 128 and ids.get(rhs(address, 128)[0], (0,))[0] == 128:
            fields.append(slot(ptr))
            append.add(n)
        else:
            sinks.append(n)
    check(len(sinks) == 3 and len(append) == (77 if trial else 0))
    if trial:
        check(set(fields) == set(range(72)))

    # Every non-recording statement and every branch remains in original order.
    # Skip only producers in the allowed subset, exclusively consumed by recordings.
    removable = set()

    def remove(i):
        if i not in ids or i in removable:
            return
        removable.add(i)
        for j in ids[i][1][2:]:
            remove(j)

    for n in append:
        for t in rows[n][1]:
            remove(t)
    body = []
    for n in range(stop, len(rows)):
        op, q = rows[n]
        if n in append or (op in (61, 65, 111, 112, 128, 132) and q[1] in removable):
            continue
        body.append(rows[n])
    check(len(removable) == (460 if trial else 0))
    # Index local results by remaining statement, globals by declaration and exact bits.
    label = {}
    for n, (op, p) in enumerate(body):
        if op in (56, 62, 247, 249, 250, 253, 254):
            continue
        label[p[0 if op == 248 else 1]] = ("id", n)
    static = {}
    for o, q in pre:
        if o in (5, 6, 71, 72, 3, 4, 14, 15, 16, 17):
            continue
        if o in (11, 19, 20, 21, 22):
            key = q[0]
            desc = q[1:]
        elif o == 23:
            key = q[0]
            desc = (label[q[1]], q[2])
        elif o in (28, 29, 30, 33):
            key = q[0]
            desc = tuple(label[x] for x in q[1:])
        elif o == 32:
            key = q[0]
            desc = (q[1], label[q[2]])
        elif o == 43:
            key = q[1]
            desc = (label[q[0]], q[2])
        elif o == 44:
            key = q[1]
            desc = (label[q[0]], *(label[x] for x in q[2:]))
        elif o == 59:
            key = q[1]
            desc = (label[q[0]], q[2], names[q[1]])
        else:
            raise ValueError(o)
        if o in (28, 29, 30):
            # Duplicate element types. Distinguish these by the named block using them.
            decl = key
            if o in (28, 29):
                ((decl, slot),) = [(r[0], r.index(key)) for op, r in pre if op == 30 and key in r[1:]]
                desc = desc + (slot,)
            desc = desc + (names[decl],)
        label[key] = static[key] = (o, desc)
    check(len(set(static.values())) == len(static))
    used = set()

    def ref(k):
        used.add(k)
        return label[k]

    flow = []
    for op, p in body:
        if op in (54, 59, 12, 247):
            literal = {54: 2, 59: 2, 12: 3, 247: 1}[op]
            q = tuple(x if n == literal else ref(x) for n, x in enumerate(p))
        else:
            check(
                op
                in (
                    56,
                    57,
                    61,
                    62,
                    65,
                    110,
                    111,
                    112,
                    124,
                    128,
                    129,
                    130,
                    131,
                    132,
                    133,
                    136,
                    139,
                    167,
                    169,
                    171,
                    174,
                    180,
                    183,
                    184,
                    186,
                    190,
                    248,
                    249,
                    250,
                    253,
                    254,
                )
            )
            q = tuple(map(ref, p))
        flow.append((op, q))
    meta = []
    for op, p in pre:
        if op in (5, 6, 16, 71, 72):
            meta.append((op, ref(p[0]), p[1:]))
        elif op in (3, 4, 14, 17):
            meta.append((op, p))
        elif op == 15:
            check(p[:1] == (5,) and p[2:4] == (1852399981, 0))
            meta.append((op, ref(p[1]), frozenset(map(ref, p[4:]))))
    declarations = Counter(d for i, d in static.items() if d[0] != 43 or i in used)
    return version, Counter(meta), declarations, flow


def verify(a, b):
    check(tuple(hashlib.sha256(item).hexdigest() for item in (a, b)) == IDENTITIES)
    x, y = graph(a, False), graph(b, True)
    check(x == y)
    return len(x[-1])


if __name__ == "__main__":
    first, second = sys.argv[1:]
    print("common function instructions", verify(Path(first).read_bytes(), Path(second).read_bytes()))
