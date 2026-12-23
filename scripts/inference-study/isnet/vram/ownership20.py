"""In-memory same-snapshot join. No name or process key in returned evidence."""
from contextlib import contextmanager
from unittest.mock import patch
import probe19
import ranks19
from ladder import check


@contextmanager
def observe(proofs, local_only):
    """Wrap ranked then refined. The owner consumes one eligible item locally."""
    snapshot, panel = ranks19.snapshot,probe19.panel
    names = {}
    missing = []

    def annotate(targets,bins):
        original = probe19.group
        items = []

        def classify(name,own=False):
            items.append(name)
            return original(name,own)

        with patch.object(probe19,"group",classify):
            groups = snapshot(targets,bins)
        check(len(groups)==len(items),"duplicate")
        names.clear()
        names.update((pid,name) for pid,name in zip(groups,items,strict=True) if pid in bins)
        missing[:] = [bool(targets-groups.keys())]
        return groups

    def collect(a,b,use,ticks,old,seconds,classify):
        try:
            out,side = panel(a,b,use,ticks,old,seconds,classify)
            large = [p for p in names if a.get(p) is not None and b.get(p) is not None
                     and a[p]>=1<<30]
            unique = len(large)==1
            once = unique and not missing[0] and not out["missing"]
            matched = False
            if once:
                p = large[0]
                matched = local_only(p,names[p])
                check(type(matched) is bool,"confirmation")
            proofs.append([matched,unique,once])
            return out,side
        finally:
            names.clear()
            missing.clear()

    with patch.object(ranks19,"snapshot",annotate),patch.object(probe19,"panel",collect):
        yield
