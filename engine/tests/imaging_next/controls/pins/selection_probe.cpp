// CPU-only observation of the two production readers, with Pipeline::build's
// argument choice. No engine, other pipeline stages or GPU are constructed.
#include "minilab.hpp"
#include "profile.hpp"
#include <iostream>

int main(int argc, char** argv) {
    if (argc != 5) {
        std::cerr << "usage: selection_probe ROOT FILM PAPER SPACE\n";
        return 2;
    }
    using spk::Json;
    const std::string root = argv[1], film = argv[2], paper = argv[3], space = argv[4];
    spk::MinilabCatalog catalog;
    spk::Profile f, p;
    spk::MinilabTable table;
    std::string error;
    Json result = Json::object();
    result.set("request", Json(film + "|" + paper));
    result.set("output", Json(space));
    auto finish = [&](const std::string& stage) {
        result.set("stage", Json(stage));
        result.set("error", Json(error));
        result.set("side", Json(double(table.side)));
        result.set("marker", stage == "selected" ? Json(double(table.values.at(0))) : Json());
        std::cout << result.dump() << '\n';
        return 0;  // Process success means a recorded observation, including a rejection.
    };
    if (!catalog.init(root, error)) return finish("init");
    if (!spk::load_profile(root, film, f, error) || !spk::load_profile(root, paper, p, error))
        return finish("profile");
    result.set("film_density", Json(f.data.base_density.at(0)));
    result.set("film_density40", Json(f.data.base_density.at(40)));
    result.set("paper_density", Json(p.data.base_density.at(0)));
    result.set("base", Json(f.info.base_stock));
    result.set("lookup", Json(f.info.stock + "|" + p.info.stock));
    if (!catalog.load(f.info.stock, p.info.stock, space, table, error)) return finish("load");
    return finish(table.side ? "selected" : "empty");
}
