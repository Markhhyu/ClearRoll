"""Offline fault injection at the data boundaries, no image libraries needed."""
import io
import struct
import unittest

import exr09
import replay09 as r


def icc():
    values = {b"desc": b"desc"+bytes(4)+struct.pack(">I", 12)+b"Linear sRGB\0",
              b"cprt": b"text"}
    for k, v in exr09.XYZ.items():
        values[k] = b"XYZ "+bytes(4)+struct.pack(">3i", *(round(x*65536) for x in v))
    for k in (b"rTRC", b"gTRC", b"bTRC"):
        values[k] = b"curv"+bytes(4)+struct.pack(">I1024H", 1024, *(round(i*65535/1023) for i in range(1024)))
    p = bytearray(240)
    p[12:24] = b"mntrRGB XYZ "
    p[36:40] = b"acsp"
    struct.pack_into(">I", p, 128, 9)
    for i,(k,v) in enumerate(values.items()):
        struct.pack_into(">4sII", p, 132+i*12,k,len(p),len(v))
        p.extend(v)
    struct.pack_into(">I", p, 0, len(p))
    return bytes(p)


def header():
    def field(name, kind, value):
        return name+b"\0"+kind+b"\0"+struct.pack("<I", len(value))+value
    data = struct.pack("<2I", 20000630, 2)
    for name in (b"dataWindow", b"displayWindow"):
        data += field(name, b"box2i", struct.pack("<4i", 0, 0, 7, 15))
    channels = b"".join(bytes([x, 0])+struct.pack("<4I", 2, 0, 1, 1) for x in b"BGR")+b"\0"
    data += field(b"channels", b"chlist", channels)
    data += field(b"compression", b"compression", b"\x03")
    data += field(b"lineOrder", b"lineOrder", b"\0")
    def attr(mime, payload):
        return struct.pack("<I", len(mime))+mime+payload
    exif = struct.pack("<2sHIHHHIII", b"II",42,8,1,274,3,1,1,0)
    data += field(b"exif", b"bytes", attr(b"image/tiff", exif))
    data += field(b"iccProfile", b"bytes", attr(b"application/vnd.iccprofile", icc()))
    data += field(b"chromaticities", b"chromaticities", exr09.CHROMA)
    return data+b"\0"+struct.pack("<Q", len(data)+9)


class Boundaries(unittest.TestCase):
    def test_linear(self):
        raw = header()
        self.assertEqual(exr09.header(io.BytesIO(raw), (8, 16))[1], (len(raw),))
        for bad in (raw[:-1], raw.replace(exr09.CHROMA, bytes(32)),
                    raw.replace(struct.pack("<HHII",274,3,1,1), struct.pack("<HHII",274,3,1,6)),
                    raw.replace(b"Linear sRGB", b"Linear xxxx"), raw.replace(b"curv", b"curo"), raw.replace(b"acsp", b"xxxx"),
                    raw.replace(b"B\0\2", b"B\0\1"), raw.replace(b"G\0\2", b"R\0\2"),
                    raw.replace(b"lineOrder\0\1\0\0\0\0", b"lineOrder\0\1\0\0\0\1")):
            with self.assertRaises(ValueError):
                exr09.header(io.BytesIO(bad), (8, 16))
        with self.assertRaises(ValueError):
            exr09.header(io.BytesIO(raw), (16, 8))

    def test_timeline(self):
        ms = 10**6
        a = [[ms*i, i] for i in (1,81,82,83,84,85,86,87,88,89)]
        b = [[ms*i, i] for i in (91,171,172,173,174,175,176,177)]
        def run(ticks, export=(25, 150), cycles=(90, 90), calls=4):
            r.trace(dict(cycles=[x*ms for x in cycles], ticks=ticks, missing=[],
                         ends=[90*ms,180*ms],export=[x*ms for x in export]), 2, True,
                    dict(costs=dict(cycle=[90]*3),slowest=[90]), calls,
                    dict(elapsedSec=1, samples=2, gapMs=90, rpcMs=dict(export_frame=125)))
        run([a,b])
        for bad in ([a], [a,a], [a,b[:-1]], [a,list(reversed(b))],
                    [a, [[91*ms,0], *b[1:]]], [a[2:],b], [[a[0]]*10,b]):
            with self.assertRaises(ValueError):
                run(bad)
        for change in (dict(export=(30,150)), dict(calls=5), dict(cycles=(90,89))):
            with self.assertRaises(ValueError):
                run([a,b], **change)

    def test_frozen_t_rejects_alias(self):
        data = r.L.read(r.L.HERE/"host_cont1.json")
        for k in ("C1-dt12b", "C1-dt24"):
            edges = data[k]["entries"][1]["nodes"]["edge"]
            for site in (2, 5):
                life = r.rule.lifetime(edges, site, False, "default")
                self.assertFalse(life["reused"])
                with self.assertRaises(ValueError):
                    r.rule.lifetime(edges, site, True, "default")
