"""Before any probe execution, require the oracle to reject damaged replies."""
import copy
import unittest

import numpy as np
from study import evaluate, response, table, M4, R2, SAMPLES, review, inputs, sha


def fake(b,a):
    m = b@a
    return dict(adapt=a.ravel(),combined=m.ravel(),samples=(SAMPLES@m.T).ravel())


class Controls(unittest.TestCase):
    def test_identity(self):
        rows = [r for r,_ in table()]
        self.assertEqual(evaluate(rows)["collision"]["flat"],[22,23,24,25])
        for wrong in (rows[:-1],rows+[rows[0]],rows[::-1],rows[1:]+rows[:1]):
            with self.assertRaises(ValueError):
                evaluate(wrong)
        for i,key,value in ((11,"hint","Sony"),(3,"legacy",M4),(23,"pair",M4),(24,"flat",""),
                            (13,"make","Other"),(5,"model","A7 M4")):
            bad = copy.deepcopy(rows)
            bad[i][key] = value
            with self.assertRaises(ValueError):
                evaluate(bad)
        with self.assertRaises(ValueError):
            evaluate([{**v,"pair":""} for v in rows])

    def test_matrix(self):
        b = np.diag([.8,1.,.9])
        a = np.array([[.9,.1,0],[0,1,0],[0,0,1]])
        data = dict(film="kodak_vision3_50d",light="D55",space="ProPhoto RGB",base=b.ravel(),
                    sensitivity=[1]*243,unknown="unknown")
        for k in ("off",M4+"_short",R2+"_short"):
            data[k] = fake(b,np.eye(3))
        data[M4],data[R2] = fake(b,a),fake(b,a@a)
        response(data)
        with self.assertRaisesRegex(ValueError,"not distinguishable"):
            review(dict(identity=dict(input=sha(inputs())),
                        result=dict(rows=[r for r,_ in table()],
                                    response={**data,M4:data["off"],R2:data["off"]})))
        for matrix in (a@b,b@a@a,np.full((3,3),np.nan)):
            with self.assertRaises(ValueError):
                response({**data,M4:{**data[M4],"combined":matrix}})
        with self.assertRaises(ValueError):
            response({**data,M4+"_short":data[M4]})


if __name__ == "__main__":
    unittest.main(verbosity=2)
