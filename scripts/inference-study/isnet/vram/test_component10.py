import struct
import unittest
import component10 as c


class Wire(unittest.TestCase):
    def test_ready_after_hole(self):
        from capture_vk10 import gate
        from types import SimpleNamespace
        guard = SimpleNamespace(stop=SimpleNamespace(exists=lambda:False), deadline=100,
                                adapter=0, low=1536)
        obs = SimpleNamespace(failure=None, adapters={0})
        points = [[i/10] for i in range(10,20)]
        self.assertEqual(gate(points,2,guard,obs)[0],10)
        for series, stamp in (([[-.001]]+points,2),(points,3),(points[-4:],2)):
            self.assertRaises(ValueError,gate,series,stamp,guard,obs)
        obs.failure = RuntimeError()
        self.assertRaises(ValueError,gate,points,2,guard,obs)

    def test_actual_wire_rejects_drift(self):
        import iir10
        case = dict(width=37, height=341, strip_rows=167, fused_fma=True,
                    weight=[.25,.5,.75], frames={k:iir10._make_pattern(37851, "mixed", 2026, i)
                                                for i,k in enumerate(("input","old_acc"))})
        eff = iir10.effective_coefficients((3.2,6.,10.), (True,)*3)
        raw = c.encode(dict(case, active_effective=eff["active_effective"],
                            coefficients=eff["coefficients"]))
        c.verify_input(raw,167)
        for offset in (8,28,40,135,136,len(raw)-1):
            changed = bytearray(raw)
            changed[offset] ^= 1
            self.assertRaises(ValueError,c.verify_input,changed,167)

    def test_words(self):
        for b in c.STRIPS:
            for mode in ("full","stream"):
                d = c.costs(b)
                p = d["planes"]
                size = 4*p if mode=="full" else p+(2*(d["strips"]-1)*6+1)*12*c.WIDTH
                image = c.layout(mode,b)[0]+bytes(size)
                self.assertIsNone(c.compare(image,image,mode,b))
                negative_zero = image[:-1]+bytes([128])
                failure = c.compare(image, negative_zero, mode, b)
                self.assertEqual((failure["maximum"],failure["mismatchedWords"]), (0,1))
                for bad in [image[1:],image[:-1],image+b"!",image[:-4]+struct.pack("<f",float("nan"))]:
                    self.assertRaises(ValueError,c.compare,image,bad,mode,b)

    def test_cost(self):
        for b, n, tail in [(64,6,21),(167,3,7)]:
            d = c.costs(b)
            self.assertEqual(d["tail"],tail)
            self.assertEqual(d["extraStateTraffic"],5*(n-1)*2664+888)
            self.assertEqual(d["scratch"],b*444+n*2664+444)
