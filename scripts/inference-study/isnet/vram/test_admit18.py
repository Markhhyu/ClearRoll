from copy import deepcopy
import unittest

from ladder import HERE, read
import admit18 as a
import test_oracle18 as q


def history():
    return {(stage,k):a.compare(packet["data"]["dense"],4608 if k.startswith("vk") else 4507)
            for stage in ("dir16","dir17") for k,packet in read(HERE/(stage+".json")).items()}


class Gate(unittest.TestCase):
    def test_compare(self):
        data = [[i*a.NS,4800,0,54,True,True,True,12.,True] for i in range(24)]
        for j in (0,11,23):
            for col,val,state in [(1,4672,"eligible"),(1,4671,"pending"),(1,4506,"pending"),
                                  (2,15,"pending"),(3,85,"stopped"),(4,False,"stopped"),
                                  (5,False,"stopped"),(6,False,"stopped"),(7,30,"pending"),
                                  (8,False,"stopped")]:
                copy = deepcopy(data)
                copy[j][col] = val
                if state=="stopped":
                    copy = copy[:j+1]
                for f in (a.window,q.quiet):
                    self.assertEqual(f(copy,4507),state)
            for col,val in ((5,1),(1,True),(7,float("nan")),(0,-1)):
                copy = deepcopy(data)
                copy[j][col] = val
                self.assertRaises(ValueError,a.window,copy,4507)
        self.assertRaises(ValueError,a.window,data+[[24*a.NS,*data[0][1:]]],4507)
        self.assertTrue(history())

    def test_node(self):
        mem = {"pid_2_luid_0x0_0x23_phys_0":131072,"pid_1_luid_0x0_0x24_phys_0":2}
        self.assertEqual(a.memory(mem,35),{2:131072})
        for bad in (False,None,-1,1.5):
            if bad is not None:
                self.assertRaises(ValueError,a.memory,{next(iter(mem)):bad},35)
        self.assertRaises(ValueError,a.memory,dict(mem,pid_2_luid_0x0_0x023_phys_0=3),35)
        u={(0,1,"3d",2):12.,(0,1,"3d",4):14.,(0,2,"3d",2):20.}
        panel = a.panel({2:23,4:42},{2:2,4:5},u,{k:v*100000 for k,v in u.items()},
                        dict.fromkeys(u,0),1.,lambda pid:"desktop" if pid==2 else "other")
        self.assertEqual(panel["engines"][0],[12,0,0,0,14,26,1])
        self.assertEqual(panel["memory"][0],[23,2,1])
        self.assertEqual(panel["missing"],0)


class Evidence(unittest.TestCase):
    def test_observer_and_trials(self):
        import results18 as r
        first,blocks = read(HERE/"cost18.json")
        self.assertEqual(r.overhead([first,blocks])["included"]["total"],48)
        for key,value in (("skew",.101),("wallMs",250),("threadMs",1000),("interval",9),
                          ("gpu",101),("memory",[]),("extra",0)):
            bad = deepcopy(blocks)
            bad[1]["samples"][2][key] = value
            self.assertRaises(ValueError,r.cost,bad)
        trials = read(HERE/"trial18.json")
        self.assertEqual(list(trials),["old","new"])
        self.assertEqual([r.trial(x)["delta"] for x in trials.values()],[125,21])
        for i in (0,1):
            bad = deepcopy(trials["new"])
            bad["panels"][i]["closed"] = False
            self.assertRaises(ValueError,r.trial,bad)
        bad = deepcopy(trials["new"])
        bad["panels"][1]["samples"][1]["source"][0] -= 1
        self.assertRaises(ValueError,r.trial,bad)
        self.assertRaises(ValueError,r.trial,dict(trials["new"],label="old"))

    def test_baselines(self):
        import results18 as r
        import life18
        self.assertEqual(r.demand(),2813)
        self.assertEqual(q.high_floor(r.demand()),5630)
        src = (HERE/"life17.py").read_text(encoding="utf8")
        wide = life18.wide_source(src)
        self.assertIn("SIZE = (6000, 4000)",wide)
        self.assertNotIn("1200*900",wide)
        self.assertRaises(ValueError,life18.wide_source,wide)
        self.assertRaises(ValueError,life18.wide_source,src+src)

    def test_program_contract(self):
        import build18
        original = (HERE/"iir17/tile_cpu17.cpp").read_text(encoding="utf8")
        prepared = build18.adapt(original)
        self.assertIn("kCpu17TileX = 12u",prepared)
        self.assertIn("tile_y = 85u",prepared)
        self.assertRaises(ValueError,build18.adapt,original+original)
        self.assertRaises(ValueError,build18.adapt,prepared)
        for blob in (b"",bytes(32),b"abc"):
            self.assertRaises(ValueError,build18.shader,blob)

    def test_protected_clock(self):
        from unittest.mock import patch
        import life18
        import reliable11

        class Host:
            def rpc(self, method):
                return [{"timings_ms":dict(print=1,post=2,readback=3,total=6,render=5,encode_write=4)}]

        times = []
        for complete in (False,True):
            with patch.object(reliable11,"host_exit",return_value=None) as close:
                def take():
                    with life18.timings(Host,times):
                        host = Host()
                        host.rpc("render_view")
                        host.rpc("export_frame")
                        if complete:
                            reliable11.host_exit(host,None,None,None)
                if complete:
                    take()
                    close.assert_called_once()
                    self.assertEqual(times[0]["export_frame"]["encode_write"],4)
                    self.assertGreater(times[0]["shutdownMs"],0)
                else:
                    self.assertRaisesRegex(ValueError,"RPC accounting",take)
                    self.assertEqual(times,[])
                self.assertIs(reliable11.host_exit,close)
