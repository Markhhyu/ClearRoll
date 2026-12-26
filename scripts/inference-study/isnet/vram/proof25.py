"""Anonymous CPU proof summaries. No inference about device execution."""
import ladder as L
from ladder import check
import verify25 as verify

# Exact word counts from the independently generated fixed/dynamic CPU fixtures.
COUNTS = (
    ((37851, 31533), (37851, 31533)),
    ((786432, 689312), (614387, 613140)),
    ((3145723, 2819514), (3113387, 3111926)),
    (None, (12582401, 12582080)),
    ((3157951, 2833057), (3131228, 3129613)),
)


def geometry(index, arm):
    w, h = verify.TIERS[index]
    if arm in ("18", "20"):
        model = verify.baseline_expect(arm, w, h)
        return model["tile_x"], model["tile_y"], None
    model = verify.iir24.tile_plan(w, h, 85, arm)
    check(model["requested_total_bytes"] <= 3932160, "requested")
    return model["tile_x"], model["tile_y"], model["chunk_rows"]


def replay(groups):
    complete = 0
    for i, ((w, h), group) in enumerate(zip(verify.TIERS, groups, strict=True)):
        plan = verify.batch_plan(i)
        check(set(group) == set(plan["arms"]), "eligible CPU arms")
        for arm, modes in group.items():
            check(set(modes) == set(verify.MODES), "CPU controls")
            tx, ty, chunk = geometry(i, arm)
            expected = (0, *COUNTS[i][int(arm != "18")])
            for mode, diff in zip(("exact", "reset-x", "reset-y"), expected, strict=True):
                p = modes[mode]
                verify.validate_proof(p, w, h, mode, tx, ty, chunk, diff)
                if arm in ("host", "device"):
                    check(dict(p, chunk_bounds=[]) == group["20"][mode], "dynamic reference")
                if arm == "device":
                    check(p == group["host"][mode], "checkpoint reference")
                for key, band in (("x_sides", 3*h), ("y_sides", 3*w), ("chunk_bounds", 3*w)):
                    for side in p[key]:
                        for name in ("before", "after"):
                            check(max(0, diff + band - 3*w*h) <= side[name] <= min(band, diff),
                                  "side coverage")
                complete += 1
    check(complete == 54, "CPU coverage")
    return complete


if __name__ == "__main__":
    print("CPU proofs", replay(L.read(L.HERE / "cpu25.json")))
