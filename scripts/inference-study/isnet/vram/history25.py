"""Historical synthetic node cross-check only. No current arm or physical completion evidence."""
import dir_nodes as nodes
import ladder as L
from ladder import check


def archive():
    old = L.read(L.HERE / "dir09c1.json")["probe24-1"]["data"]
    check(old["state"] == "passed" and old["raw"] is False and old["hosts"] == old["done"] == 4
          and old["clean"] is old["match"] is True, "historical group")
    records = []
    for variant, item in zip("TOOT", old["entries"], strict=True):
        e = item["entry"]
        data, sample = e["nodes"], e["sample"]
        dims = sample["row"]["dims"]
        check(e["variant"] == variant and dims == [6000, 4000], "historical order")
        index = nodes.records(data, dims, sample["trace"])
        peak = nodes.attribution(index, dims)
        loans = [nodes.lifetime(data, j) for j in (2, 5)]
        check(all(r["reused"] == (variant == "O") for r in loans), "physical identity")
        check(variant == "O" or peak["eligible"], "historical ties")
        records.append(dict(variant=variant, peak=peak, loans=loans,
                            submitAndFlush=data["frame"][0][2:],
                            nodes=[[nodes.SITES[j], v["request"], v["capacity"],
                                    v["idle"], v["pending"], v["persistent"]]
                                   for j, v in sorted(index["req"].items())]))
    check(records[0] == records[-1] and records[1] == records[2], "repeat identity")
    return records[:2]


if __name__ == "__main__":
    for row in archive():
        print("DIR-09C1 historical only", row)
