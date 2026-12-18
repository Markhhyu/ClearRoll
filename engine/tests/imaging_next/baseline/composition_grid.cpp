// Replay only the CPU grid with the B0 WP-3E objects. No device readback.
#include "optical_dodge_burn.hpp"

#include <cstdio>
#include <iostream>
#include <string>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

int main() {
#ifdef _WIN32
    if (_setmode(_fileno(stdout), _O_BINARY) == -1) return 1;
#endif
    std::string line, error;
    spk::Json request;
    std::vector<spkhost::LocalLayer> layers;
    if (!std::getline(std::cin, line) || !spk::Json::parse(line, request, error) ||
        !spkhost::parse_dodge_burn_layers(request.at("adjustments"), layers, error) ||
        layers.size() != 1 || spkhost::dodge_burn_has_subject(layers)) {
        std::cerr << error;
        return 1;
    }
    spkhost::DodgeBurnMapPlan plan;
    const auto key = request.at("adjustments").at("opticalDodgeBurn").dump();
    // Original synthetic probe expects only the 320x240 plane on stdout.
    const bool raw = request.at("with_coverage").as_bool(false);
    const int w = raw ? request.at("width").as_int(0) : 320;
    const int h = raw ? request.at("height").as_int(0) : 240;
    if (w < 1 || h < 1 || w > 4096 || h > 4096 ||
        !spkhost::prepare_dodge_burn_map(layers, {}, w, h, key, "", {}, plan, error) ||
        !plan.active || !plan.upload || plan.ev.size() != size_t(w) * h) {
        std::cerr << error;
        return 1;
    }
    if (std::fwrite(plan.ev.data(), sizeof(float), plan.ev.size(), stdout) != plan.ev.size()) return 1;
    if (!raw) return 0;
    const auto mask = spkhost::mask_coverage(layers.front(), w, h, {});
    return std::fwrite(mask.data(), 1, mask.size(), stdout) == mask.size() ? 0 : 1;
}
