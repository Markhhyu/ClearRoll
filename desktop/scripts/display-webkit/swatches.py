"""Compare an explicitly supplied, tightly cropped colour chart to its own CSS control."""
import json
import sys


def compare(pixels):
    if len(pixels) not in (3, 4):
        raise ValueError("expected CSS, Display P3, sRGB and optional WebGL2")
    reference = pixels[0]
    if max(reference) - min(reference) < 20 or not reference[0] > reference[1] > reference[2]:
        raise ValueError("missing warm CSS control")
    errors = [max(abs(a - b) for a, b in zip(rgb, reference, strict=True)) for rgb in pixels[1:]]
    if max(errors) > 2:
        raise ValueError(f"swatches disagree with CSS: {pixels}, channel deltas: {errors}")
    return {"max_delta_vs_css": errors, "webgl2": len(pixels) == 4}


def sample(crop):
    width, height = crop.get_width(), crop.get_height()
    columns = round(2 * width / height)
    if height < 32 or columns not in (3, 4) or abs(2 * width - columns * height) > 8:
        raise ValueError("crop both rows tightly, without window chrome or margins")
    data = crop.get_pixels()
    stride, channels = crop.get_rowstride(), crop.get_n_channels()

    def patch(x, y):
        values = []
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                offset = (y + dy) * stride + (x + dx) * channels
                if channels == 4 and data[offset + 3] != 255:
                    raise ValueError("unexpected transparency")
                values.append(data[offset:offset+3])
        return [sorted(c)[12] for c in zip(*values)]

    pixels = []
    for index in range(columns):
        x = round(width * (index + 0.5) / columns)
        marker = patch(x, height * 3 // 4)
        if (index % 2 == 0 and max(marker) > 64) or (index % 2 and min(marker) < 160):
            raise ValueError(f"missing black/white registration mark at column {index+1}")
        pixels.append(patch(x, height // 4))
    return {"pixels": pixels, **compare(pixels)}


if __name__ == "__main__":
    from gi.repository import GdkPixbuf
    if len(sys.argv) != 2:
        sys.exit("provide one cropped PNG")
    info = GdkPixbuf.Pixbuf.get_file_info(sys.argv[1])
    if not info or not info[0] or info[0].get_name() != "png" or max(info[1:]) > 4096:
        sys.exit("expected a cropped PNG no larger than 4096 px per side")
    print(json.dumps({"stage": "supplied-crop", **sample(GdkPixbuf.Pixbuf.new_from_file(sys.argv[1]))}))
