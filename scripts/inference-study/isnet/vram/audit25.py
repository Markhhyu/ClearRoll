"""Post-capture checks, isolated from the frozen target preselection code."""
import ladder as L
import results25
from ladder import check, number


def audit(packet):
    check(len(packet["groups"]) == 4, "incomplete ladder")
    for g in packet["groups"]:
        number(g["gateSeconds"], .001, 899.999999)
        check(sum(x["row"]["elapsedSec"] for x in g["samples"]) < g["gateSeconds"], "duration")
    result = results25.replay(packet)
    screen = packet["screen"]
    check(screen["rawAccess"] is False, "access")
    counts = {}
    for limit in (5630, 5709, screen["required"]):
        hits = free_only = run = longest = 0
        for _, free, gpu, _, _, _, _, cpu, _ in screen["points"]:
            free_only += free >= limit
            passed = free >= limit and gpu < 30 and cpu < 40
            hits += passed
            run = run + 1 if passed else 0
            longest = max(run, longest)
        counts[limit] = [free_only, hits, longest]
    check(counts[screen["required"]][1:] ==
          [result["screen"]["eligible"], result["screen"]["longest"]], "screen")
    return dict(result, lines=counts)


if __name__ == "__main__":
    print(audit(L.read(L.HERE / "budget25.json")))
