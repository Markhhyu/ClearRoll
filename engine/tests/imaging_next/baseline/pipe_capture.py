"""Windows coordinator only. Reuse the offline quarantine and paired pixel witnesses."""

import sys

import pipe_build
import pipe_plan as plan
import wire_capture as base
from raw_checks import Reject, check


class Proof(base.Proof):
    def __init__(self, mode, diagnostic, paired):
        super().__init__(mode, diagnostic, paired)
        self.settings["pipe"] = True

    def record(self, folder, arm, i, reps, events):
        self.stale.append(sum(e["status"] != "presented" for e in events))
        check(not self.stale[-1], "presentation")
        offset = i - reps - 1
        if offset >= 0 and offset % 2 == 0:
            data = base.desk.read(folder / "step.json")["receipt"]
            segment = {0: self.mode, 2: "B", 4: "miss", 6: "A"}[offset]
            plan.receipt(data, segment, 2 if offset else 3 + reps, self.settings["audit"])
            if offset and segment != "A":
                plan.roundtrip(data)
            if not offset:
                pair = self.paired.setdefault(arm, {})
                pair[self.mode] = data
                if len(pair) == 2:
                    plan.compare(pair["A"], pair["B"], arm)
            self.reads.append(data)


def collect(opts, out):
    base.run(opts, out, pipe_build, plan, Proof, True)


if __name__ == "__main__":
    try:
        base.main(collect)
    except Reject as exc:
        base.emit(stop=str(exc), **exc.numbers)
        sys.exit(2)
    except Exception:  # noqa: BLE001 - redact all private text
        tb = sys.exc_info()[2]
        while tb.tb_next:
            tb = tb.tb_next
        base.emit(stop="private error", line=tb.tb_lineno)
        sys.exit(2)
