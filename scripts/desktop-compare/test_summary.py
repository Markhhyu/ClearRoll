import unittest
from summarize import planned, reduce_report

DEVICE = "NVIDIA Test GPU"
SENSOR = DEVICE + ", 600.01, 9, 46.2, 3000, 8000"


def backend(mode, arm):
    upload = mode != "resident"
    count = 53 if upload else 1
    if arm == "T":
        return dict(vendor="nvidia", architecture="test", device="", fallback=False, ua="test",
                    format="bgra8unorm", upload=upload, count=53, last=52, writes=count,
                    loads=53 if mode == "transfer" else 1)
    if arm == "Q":
        return [f'Qt 6.8.3 Vulkan QRhiDriverInfo(deviceName="{DEVICE}" deviceId=0x1234 '
                f'vendorId=0x10de deviceType=Discrete) upload {str(upload).lower()}',
                "QRhi::finish successes 53", f"updates 52 textures {count}"]
    return [f'adapter="{DEVICE}" backend=Vulkan type=DiscreteGpu format=Bgra8Unorm '
            'present=Fifo size=PhysicalSize { width: 960, height: 640 } origin=Ok(80, 100)',
            f"mode={mode} frames=53 uploads={count}"]


def batch():
    rows = []
    for mode, block, arm in planned():
        x = [7.] * 45 + [16., 20., 60.]
        rows.append(dict(mode=mode, block=block, arm=arm, hz=120, endpoint="fence", warm=[9.]*4,
                         timing=x, p50=7., p95=16., peak=60., stalls=1, first=520., total=1500.,
                         backend=backend(mode, arm),
                         checks=[dict(step=n, maximum=n % 2, above_one=0, differing_pixels=n % 2)
                                 for n in (0, 1, 4, 52)],
                         usage=dict(processes=1, private_mib=100, rss_mib=200)))
    loads = [[mode, block, SENSOR, 12.5] for mode in ("resident", "upload", "transfer")
             for block in range(6)]
    return dict(pilot=None, rows=rows, loads=loads, digest="ab"*32, seconds=80.,
                before=SENSOR, after=SENSOR)


class Checks(unittest.TestCase):
    def test_pair(self):
        import copy
        report = batch()
        report["loads"] = report["loads"][-6:]
        template = report["rows"][-1]
        report["rows"] = []
        for block, order in enumerate(("AB", "BA", "BA", "AB", "AB", "BA")):
            for symbol in order:
                b = symbol == "B"
                row = copy.deepcopy(template)
                row.update(variant=symbol, block=block)
                row["backend"].update(paired=True, shared=b, stamps=52, released=52 if b else 0)
                report["rows"].append(row)
        result = reduce_report(report, bridge=True)
        self.assertEqual((result["runs"], result["steps"], result["checked"]), (12, 576, 48))
        for field, value in (("paired", False), ("shared", False), ("released", 51), ("stamps", 51)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                broken = copy.deepcopy(report)
                broken["rows"][1]["backend"][field] = value
                reduce_report(broken, bridge=True)
        with self.assertRaises(ValueError):
            reduce_report(report, bridge=False)
        report["rows"][:2] = report["rows"][1::-1]
        with self.assertRaises(ValueError):
            reduce_report(report, bridge=True)

    def test_positive(self):
        result = reduce_report(batch())
        self.assertEqual((result["steps"], result["checked"]), (2016, 168))
        self.assertEqual(result["pairs"]["resident-Q"], dict(delta=0, interval=[0, 0], faster=0))
        self.assertEqual(result["groups"]["transfer-T"]["stalls"], 6)
        self.assertNotIn(DEVICE, str(result))

    def test_last_partial_has_all_rows_but_no_final_sensor_or_clock(self):
        report = batch()
        del report["after"], report["seconds"]
        self.assertEqual((len(report["rows"]), len(report["loads"])), (42, 18))
        with self.assertRaises(ValueError):
            reduce_report(report)

    def test_incomplete_or_mixed_batch(self):
        for field in ("before", "after", "seconds", "pilot", "digest", "loads"):
            with self.subTest(missing=field), self.assertRaises(ValueError):
                report = batch()
                del report[field]
                reduce_report(report)
        for patch in (dict(pilot="all"), dict(pilot=False), dict(digest="a"*63), dict(digest="g"*64),
                      dict(seconds=901), dict(seconds=1), dict(seconds=float("nan")),
                      dict(after=SENSOR.replace("600.01", "600.03")), dict(loads=[None]*18)):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                reduce_report({**batch(), **patch})

    def test_sensor_gates(self):
        for field, value in ((0, "resident"), (1, 0), (3, float("inf")), (3, 101),
                             (2, SENSOR.replace("46.2", "80")), (2, SENSOR.replace("3000", "6720")),
                             (2, SENSOR.replace("3000", "nan")), (2, SENSOR.replace("GPU", "GPU 2")),
                             (2, SENSOR.replace("8000", "8192")), (2, SENSOR + "\n" + SENSOR)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                report = batch()
                report["loads"][-1][field] = value
                reduce_report(report)

    def test_wrong_backend_or_receipt(self):
        for index, field, value in (
            (0, "vendor", "other"), (0, "fallback", True), (0, "fallback", None),
            (0, "error", "lost"), (0, "writes", True), (0, "count", 52), (0, "last", 51),
            (0, "architecture", "other"), (0, "upload", True), (-1, "loads", 1),
            (1, 0, backend("resident", "Q")[0].replace(DEVICE, "NVIDIA Other GPU")),
            (1, 1, "QRhi::finish successes 530"), (1, 2, "updates 52 textures 10"),
            (2, 0, backend("resident", "R")[0].replace("Vulkan", "Dx12")),
            (2, 1, "mode=resident frames=53 uploads=11"), (2, 1, "mode=upload frames=53 uploads=1"),
        ):
            with self.subTest(index=index, field=field, value=value), self.assertRaises(ValueError):
                report = batch()
                report["rows"][index]["backend"][field] = value
                reduce_report(report)

    def test_record_evidence(self):
        for change in (
            lambda rows: rows.pop(),
            lambda rows: rows.reverse(),
            lambda rows: rows[0].pop("backend"),
            lambda rows: rows[1]["backend"].append("updates 52 textures 1"),
            lambda rows: rows[0].update(p95=20.),
            lambda rows: rows[0].update(endpoint="gdi"),
            lambda rows: rows[0].update(hz=60),
            lambda rows: rows[0].update(first=float("nan")),
            lambda rows: rows[0].update(total=float("inf")),
            lambda rows: rows[0].update(total=45001.),
            lambda rows: rows[0].update(stalls=True),
            lambda rows: rows[0].update(warm=[float("nan")]*4),
            lambda rows: rows[0]["usage"].update(private_mib=float("inf")),
            lambda rows: rows[0]["usage"].update(processes=0),
            lambda rows: rows[1]["checks"].pop(1),
            lambda rows: rows[3]["checks"][1].update(maximum=2),
            lambda rows: rows[3]["checks"][1].update(differing_pixels=0),
            lambda rows: rows[-1]["timing"].__setitem__(12, float("nan")),
        ):
            with self.subTest(line=change.__code__.co_firstlineno), self.assertRaises(ValueError):
                report = batch()
                change(report["rows"])
                reduce_report(report)


if __name__ == "__main__":
    unittest.main()
