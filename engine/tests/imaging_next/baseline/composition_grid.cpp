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
    if (!spkhost::prepare_dodge_burn_map(layers, {}, 320, 240, key, "", {}, plan, error) ||
        !plan.active || !plan.upload || plan.ev.size() != 320 * 240) {
        std::cerr << error;
        return 1;
    }
    return std::fwrite(plan.ev.data(), sizeof(float), plan.ev.size(), stdout) == plan.ev.size() ? 0 : 1;
}
