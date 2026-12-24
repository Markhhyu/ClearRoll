"""Local coordinator only. No private fields cross the receipt boundary."""

import sys

import thumb_build
import thumb_plan as plan
import wire_capture as base
from raw_checks import Reject, check


class Proof(base.Proof):
    def __init__(self, mode, diagnostic, paired):
        super().__init__(mode, diagnostic, paired)
        self.settings["thumb"] = "desktop"
        self.marks = []

    @staticmethod
    def viewport(meta, sample, synthetic):
        expected = (864, 720) if synthetic else (1587, 1059)
        w, h = meta["w"], meta["h"]
        check(meta["viewport"] == [1587, 900], "viewport")
        check((w, h) == (expected[::-1] if sample % 2 else expected), "startup Fit", w=w, h=h)

    def record(self, folder, arm, i, reps, events):
        self.stale.append(sum(e["status"] != "presented" for e in events))
        check(not self.stale[-1], "presentation")
        offset = i - reps - 1
        if offset >= 0 and offset % 2 == 0:
            step = base.desk.read(folder / "step.json")
            check(step.get("desktop") == [1, 0, 0, 0], "desktop lane")
            self.marks.append(step["desktop"])
            data = step["receipt"]
            witness = bytes(data.pop("fingerprint"))
            shape = (*data["jpeg"][1:], witness)
            check(len(witness) == 32 and self.paired.setdefault(arm, shape) == shape, "thumb pixels")
            data["jpeg"].extend([0, 0, 1])
            plan.receipt(
                data,
                {0: self.mode, 2: "B", 4: "B", 6: "A"}[offset],
                2 if offset else reps + 3,
                self.settings["audit"],
            )
            self.reads.append(data)

    def finish(self, arm, rows, reps):
        result = super().finish(arm, rows, reps)
        plan.bind(dict(result, arm=arm, warm=rows[:3], rows=rows[3 : 3 + reps]))
        result["desktop"], self.marks = self.marks, []
        return result


def collect(opts, out):
    base.run(opts, out, thumb_build, plan, Proof, True)


if __name__ == "__main__":
    try:
        base.main(collect)
    except Reject as exc:
        base.emit(stop=str(exc), **exc.numbers)
        sys.exit(2)
    except Exception:  # noqa: BLE001 - never expose private exceptions
        tb = sys.exc_info()[2]
        while tb.tb_next:
            tb = tb.tb_next
        base.emit(stop="private error", line=tb.tb_lineno)
        sys.exit(2)
