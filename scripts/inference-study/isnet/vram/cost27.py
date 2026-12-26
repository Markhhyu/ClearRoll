"""Deterministic payload and fence counts. No allocation or timing evidence."""
import json
import plan27
import verify25
from ladder import check


def workload(index):
    width, height = plan27.TIERS[index]
    rows = []
    for arm in plan27.ELIGIBLE_ARMS[index]:
        if arm in ("18", "20"):
            plan = verify25.baseline_expect(arm, width, height)
            requested = plan["request_total"]
            limit = plan["requested_limit_bytes"]
            chunk = None
        else:
            target = verify25.iir24
            plan = target.tile_plan(width, height, 85, arm)
            cost = target.cost_model(width, height, 85, arm)
            check(cost["model_only"] and not cost["measured"], "scope")
            requested = cost["device_requested_bytes"]
            limit = cost["requested_budget_limit_bytes"]
            chunk = plan["chunk_rows"]
        check(0 < requested <= limit and (arm == "18" or limit == 3932160), "request")
        tx, ty = plan["tile_x"], plan["tile_y"]
        rows.append(dict(arm=arm, requested=requested, tile=[tx, ty], chunk=chunk,
                         last=[(width - 1) % tx + 1, (height - 1) % ty + 1],
                         payload=plan["total_transfer_bytes"], unpack=plan["host_unpack_bytes"],
                         waits=plan["fence_waits"], commands=plan["commands"]))
    return dict(dims=[width, height], modelOnly=True, arms=rows)


if __name__ == "__main__":
    for i in plan27.PRIORITY_TIERS:
        print(json.dumps(workload(i)))
