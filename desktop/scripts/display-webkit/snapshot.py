"""Sample the WebKitGTK page snapshot, before physical monitor correction."""
import json
import sys
from pathlib import Path

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2

from swatches import compare

backend, chart, *args = sys.argv[1:]
if args not in ([], ["--session"]):
    sys.exit("expected backend chart [--session]")
session = bool(args)
window = Gtk.Window()
window.set_default_size(320, 160)
view = WebKit2.WebView()
window.add(view)
display = window.get_display().__gtype__.name
expected = {"x11": "GdkX11Display", "wayland": "GdkWaylandDisplay"}[backend]
if display != expected:
    raise RuntimeError(f"Expected {expected}, got {display}")

result = {}


def snapshot_ready(webview, task, detail):
    try:
        surface = webview.get_snapshot_finish(task)
        scale = webview.get_scale_factor()
        count = 4 if isinstance(detail["renderer"], list) else 3
        pixels = []
        for index in range(count):
            x, y = (32 + 64 * index) * scale, 32 * scale
            pixbuf = Gdk.pixbuf_get_from_surface(surface, x, y, 1, 1)
            pixels.append(list(pixbuf.get_pixels()[:3]))
        result.update(detail, backend=display, pixels=pixels, stage="webkit-snapshot",
                      scale=scale, session=session)
        if session:
            result["comparison"] = compare(pixels)
        else:
            # Also test the crop reader against the known, pre-compositor chart.
            from swatches import sample
            crop = Gdk.pixbuf_get_from_surface(surface, 0, 0, 64 * scale * count, 128 * scale)
            result["comparison"] = sample(crop)
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        Gtk.main_quit()


def title_changed(webview, _):
    title = webview.get_title() or ""
    if not title.startswith("{"):
        return
    detail = json.loads(title)
    if "error" in detail:
        result.update(detail)
        Gtk.main_quit()
        return
    webview.get_snapshot(WebKit2.SnapshotRegion.VISIBLE, WebKit2.SnapshotOptions.NONE,
                         None, snapshot_ready, detail)


window.connect("delete-event", lambda *_: Gtk.main_quit())
view.connect("notify::title", title_changed)
window.show_all()
view.load_uri(Path(chart).resolve().as_uri())
GLib.timeout_add_seconds(30, Gtk.main_quit)
Gtk.main()
print(json.dumps(result), flush=True)
if "error" in result or "pixels" not in result:
    sys.exit(result.get("error", "Timed out waiting for the WebKitGTK snapshot"))
if session:
    # Keep the user's own desktop available for a manual screenshot. No screen capture API.
    window.set_title("ClearRoll — " + display + " — " + str(len(result["pixels"])) + " columns")
    GLib.timeout_add_seconds(90, Gtk.main_quit)
    Gtk.main()
for pixel in ([] if session else result["pixels"]):
    if max(abs(v - ref) for v, ref in zip(pixel, (190, 117, 72), strict=True)) > 2:
        sys.exit(f"Unexpected {display} swatch: {pixel}")
if isinstance(result["renderer"], dict):
    print("[SKIP]", display, result["renderer"]["skipped"])
