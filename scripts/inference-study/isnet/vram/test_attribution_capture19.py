"""Synthetic, in-memory Windows query substitutions only."""
import unittest
from unittest.mock import patch

import attribution19 as capture
import detail19
import ranks19
import probe19


class AttributionCapture(unittest.TestCase):
    def record(self, *, missing=False, second=False):
        def fake(pids,bins):
            groups = {}
            for p in (3,2,1):
                if missing and p==3:
                    continue
                groups[p] = probe19.group({1:"llama-server.exe",2:"unrecognized.exe",3:"dwm.exe"}[p])
                if p!=3:
                    bins[p] = 0,0
            return groups

        extra, parts, annotations = [],[],[]
        with (patch.object(ranks19,"snapshot",fake),capture.attribution(extra),
              ranks19.ranked(annotations),detail19.refined(parts)):
            a = {1:1<<30,2:(1<<30 if second else 1),3:1<<30}
            b = dict.fromkeys(a,1)
            groups = probe19.categories(set(a))
            arms = [(1,1,120,101),(2,1,60,30),(2,2,60,20),(3,2,100,103),
                    (4,1,111,95),(4,2,0,105)]
            use = {(0,n,"3d",p):u for n,p,u,t in arms}
            ticks = {(0,n,"3d",p):100000*t for n,p,u,t in arms}
            _,side = probe19.panel(a,b,use,ticks,dict.fromkeys(ticks,0),1.,
                                   lambda p:groups.get(p,14))
        self.assertEqual(len(extra),1)
        self.assertEqual(side["invalidNodes"],4)
        large = extra[0]["large"]
        self.assertEqual(large[4],[1<<30,1,1])
        self.assertEqual([sum(x) for x in zip(*large)],annotations[0]["sizes"][-1])
        self.assertEqual(annotations[0]["own"][0],parts[0][14])
        return sorted(extra[0]["nodes"],key=lambda n:n["ticks"])

    def test_join(self):
        rows = self.record()
        self.assertEqual([x["link"] for x in rows],["normal","both","absent","rate"])
        self.assertEqual([x["over"] for x in rows],[[0,0,0],[0,0,1],[0,1,0],[1,1,0]])
        self.assertEqual([x["winner"] for x in rows],[False,True,False,False])
        for setting in ({"missing":True},{"second":True}):
            self.assertEqual({x["link"] for x in self.record(**setting)},{"unknown"})

    def test_known_and_unknown(self):
        self.assertEqual(capture.category("unrecognized.exe"),0)
        self.assertEqual(capture.category("VLC.EXE"),6)
        self.assertEqual(len(capture.CLASSES),len(capture.TERMS)+1)
