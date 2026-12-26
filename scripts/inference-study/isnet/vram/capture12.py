"""Standalone repeat-export diagnostic. Never enable for the FIR pairs."""
from contextlib import contextmanager
from unittest.mock import patch

from ladder import check


@contextmanager
def repeat_export(results):
    import dir_capture as dc
    c = dc.pc.c
    rpc = dc.pc.m.host.Host.rpc
    export = c.export

    def repeat(h, path, size, photo, recipe):
        first = export(h, path, size, photo, recipe)

        def separate(method, **kwargs):
            check(method == "export_frame", "method")
            result = rpc(h, method, **kwargs)
            check(result[0]["print_cached"] is False, "repeat-cache")
            return result

        with patch.object(h, "rpc", separate):
            second = export(h, path.with_name("second.tif"), size, photo, recipe)
        pressure = rpc(h, "memory_report")[0]["pressure"]
        check(not pressure["critical_pending"] and not pressure["critical_events"], "pressure")
        check(first[0] == second[0], "pair")
        results.append(dict(exact=True, uncached=True, rpc=second[1], print=second[2],
                            encode=second[3]))
        return first

    with patch.object(c, "export", repeat):
        yield
