// Synthetic diagnostic only. Use the same local_adjust object as the B0 host.
// A vertical subject boundary well outside the brush tests the rasterizer
// without inference, RAW decode, GPU caches, desktop history or an export.
#include "local_adjust.hpp"
#include "subject_mask.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <vector>

int main() {
    spkhost::SubjectMask mask;
    mask.w = 384;
    mask.h = 256;
    for (unsigned y = 0; y < mask.h; ++y) {
        for (unsigned x = 0; x < mask.w; ++x) {
            mask.sdf.push_back(float((x + 0.5 - 0.61 * mask.w) / mask.h));
        }
    }
    spkhost::BrushStroke pen;
    pen.points = {{0.22, 0.28}, {0.26, 0.30}};
    pen.radius = 0.08;
    pen.feather = 0.35;

    for (unsigned width : {768u, 1536u}) {
        const unsigned height = width * 2 / 3;
        spkhost::LocalLayer subject;
        subject.kind = 2;
        subject.feather = 0.35;
        subject.exposure_ev = -1;
        auto brush = subject;
        brush.kind = 3;
        brush.strokes = {pen};
        brush.exposure_ev = 1.5;
        auto refined = subject;
        refined.strokes = {pen};
        std::vector<float> plain, separate, baked;
        spkhost::rasterize_print_exposure_grid({subject}, mask, width, height, plain);
        spkhost::rasterize_print_exposure_grid({subject, brush}, mask, width, height, separate);
        spkhost::rasterize_print_exposure_grid({refined}, mask, width, height, baked);
        if (plain.size() != width * height || separate.size() != plain.size() ||
            baked.size() != plain.size()) return 1;
        float far = 0, control = 0, near = 0;
        unsigned changed = 0;
        for (size_t i = 0; i < plain.size(); ++i) {
            const auto d = std::abs(baked[i] - plain[i]);
            if (i % width >= width / 2) {
                far = std::max(far, d);
                control = std::max(control, std::abs(separate[i] - plain[i]));
                changed += d > 0;
            } else {
                near = std::max(near, d);
            }
        }
        std::printf("width=%u separate_far=%g refined_far=%g changed=%u near=%g\n",
                    width, control, far, changed, near);
        if (!(near > 0 && control == 0)) return 1;
        if (far > 0) return 2;  // fail the zero far-field requirement
    }
    return 0;
}
