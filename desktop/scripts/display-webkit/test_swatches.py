import unittest

from swatches import compare, sample


class Chart:
    def __init__(self, columns, size, channels):
        self.columns, self.size, self.channels = columns, size, channels

    def get_width(self):
        return self.columns * self.size

    def get_height(self):
        return self.size * 2

    def get_rowstride(self):
        return self.get_width() * self.channels + 4

    def get_n_channels(self):
        return self.channels

    def get_pixels(self):
        def rgb(pixel):
            return bytes(pixel + [255] * (self.channels - 3))
        row = rgb([182, 110, 65]) * self.get_width() + bytes(4)
        marks = b"".join(rgb([255 * (i % 2)] * 3) * self.size for i in range(self.columns))
        return row * self.size + (marks + bytes(4)) * self.size


class Tests(unittest.TestCase):
    def test_shifted_control_and_scale(self):
        for count in (3, 4):
            for size in (64, 96, 128):
                for channels in (3, 4):
                    result = sample(Chart(count, size, channels))
                    self.assertEqual(result["max_delta_vs_css"], [0] * (count - 1))
                    self.assertEqual(result["webgl2"], count == 4)

    def test_missing_conversion_and_blank(self):
        control = [190, 117, 72]
        compare([control, [192, 115, 72], control])
        for pixels in ([control, [180, 120, 80], control], [[0, 0, 0]] * 4,
                       [control] * 2, [control, control, control, [193, 117, 72]]):
            with self.assertRaises(ValueError):
                compare(pixels)

    def test_bad_crop(self):
        crop = Chart(4, 64, 3)
        data = crop.get_pixels()
        crop.get_pixels = lambda: data[:crop.get_rowstride() * 64] * 2
        with self.assertRaisesRegex(ValueError, "registration"):
            sample(crop)
        with self.assertRaisesRegex(ValueError, "crop"):
            sample(Chart(2, 64, 3))


if __name__ == "__main__":
    unittest.main()
