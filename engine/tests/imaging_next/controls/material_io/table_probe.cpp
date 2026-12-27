// Isolated CPU-only readback of the production profile and print table readers.
// Call from a new private output directory, one trusted input and one id per process.
#include "minilab.hpp"
#include "profile.hpp"

#include <bit>
#include <cstdio>
#include <iostream>
#include <limits>
#include <string>

namespace {
static_assert(std::endian::native == std::endian::little);
static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559);
static_assert(sizeof(std::uint32_t) == 4);

bool emit(const std::string& id, const spk::MinilabTable& table) {
    // Fixed basename, exclusive create. Failed writes remain ineligible evidence.
    std::FILE* f = std::fopen((id + ".bin").c_str(), "wbx");
    if (!f) return false;
    const bool ok = std::fwrite(&table.side, sizeof(table.side), 1, f) == 1 &&
                    std::fwrite(table.lo, sizeof(float), 3, f) == 3 &&
                    std::fwrite(table.inv_span, sizeof(float), 3, f) == 3 &&
                    std::fwrite(table.values.data(), sizeof(float), table.values.size(), f) ==
                        table.values.size();
    return std::fclose(f) == 0 && ok;
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 6) {
        std::cerr << "usage: table_probe ROOT FILM PAPER SPACE tNN\n";
        return 2;
    }
    const std::string root = argv[1], film = argv[2], paper = argv[3], space = argv[4], id = argv[5];
    if (id.size() != 3 || id[0] != 't' || id.find_first_not_of("0123456789", 1) != std::string::npos)
        return 2;
    spk::Profile f, p;
    spk::MinilabCatalog catalog;
    spk::MinilabTable table;
    std::string error;
    using spk::Json;
    Json out = Json::object();
    out.set("id", Json(id));
    out.set("request", Json(film + "|" + paper));
    out.set("output", Json(space));
    auto record = [&](const std::string& stage) {
        out.set("stage", Json(stage));
        out.set("error", Json(error));
        out.set("side", Json(double(table.side)));
        out.set("count", Json(double(table.values.size())));
        std::cout << out.dump() << '\n';
        return 0;
    };
    if (!catalog.init(root, error)) return record("init");
    if (!spk::load_profile(root, film, f, error) || !spk::load_profile(root, paper, p, error))
        return record("profile");
    out.set("lookup", Json(f.info.stock + "|" + p.info.stock));
    out.set("film_base", Json(f.info.base_stock));
    out.set("paper_base", Json(p.info.base_stock));
    if (!catalog.load(f.info.stock, p.info.stock, space, table, error)) return record("load");
    if (!table.side) return record("empty");
    if (!emit(id, table)) return 3;
    return record("selected");
}
