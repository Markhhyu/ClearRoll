import unittest
from unittest.mock import patch
import detail19
import ownership20
import probe19
import ranks19


class Join(unittest.TestCase):
    def test_single_snapshot(self):
        def fake(targets,bins):
            groups = {}
            for pid in (2,1):
                groups[pid] = probe19.group("fixture.exe")
                bins[pid] = 0,0
            return groups

        for second,missing in ((True,False),(False,True),(False,False)):
            proofs, items, parts, annotations = [],[],[],[]
            def match(pid,name):
                items.append(pid)
                return name=="fixture.exe"
            with (patch.object(ranks19,"snapshot",fake),ownership20.observe(proofs,match),
                  ranks19.ranked(annotations),detail19.refined(parts)):
                a = {1:1<<30,2:(1<<30 if second else 15)}
                b = {1:1,2:2}
                groups = probe19.categories({1,2,3} if missing else {1,2})
                key = (0,1,"3d",1)
                probe19.panel(a,b,{key:3},{key:300000},{key:0},1.,groups.get)
            complete = not missing and not second
            self.assertEqual(items,[1] if complete else [])
            self.assertEqual(proofs,[[complete,not second,complete]])
            self.assertEqual(annotations[0]["sizes"][-1][2],1+int(second))
            self.assertNotIn("fixture",str((proofs,parts,annotations)))
