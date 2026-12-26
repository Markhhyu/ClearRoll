// X: same release libraries as the B1 stage walk, but only use the public ABI.
// Run in an isolated, freshly provisioned directory with a verified fixture.
#include <spektrafilm/spk_engine.h>
#include <bit>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <memory>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr std::size_t w = 64, h = 48;
void require(bool ok, const char* step) {
    if (!ok) throw std::runtime_error(step);
}
void store(const char* file, const void* src, std::size_t len) {
    require(src && len, "empty output");
    std::FILE* fp = std::fopen(file, "wbx");
    require(fp != nullptr, "output exists");
    const auto bytes = std::fwrite(src, 1, len, fp);
    require(std::fclose(fp) == 0 && bytes == len, "write failed");
}
void save(const char* file, const char* json) {
    require(json != nullptr, "absent result");
    store(file, json, std::char_traits<char>::length(json));
}
struct Frame {
    spk_result value{};
    ~Frame() { spk_result_free(&value); }
};
} // namespace

int main(int argc, char** argv) try {
    static_assert(std::endian::native == std::endian::little && sizeof(float) == 4);
    require(argc == 2, "usage: public_render <resources>");
    const char* times = std::getenv("SPEKTRAFILM_NODE_TIMINGS");
    require(times && std::string(times) == "1", "node proof missing");
    std::ifstream p("params.json", std::ios::binary);
    std::string recipe(std::istreambuf_iterator<char>(p), {});
    require(!recipe.empty() && recipe.find('\0') == std::string::npos, "recipe");
    std::vector<float> scene(w * h * 3);
    std::ifstream input("scene.f32", std::ios::binary);
    input.read(reinterpret_cast<char*>(scene.data()), scene.size() * sizeof(float));
    require(input && input.peek() == EOF, "scene");
    const spk_image image{scene.data(), w, h, 3};
    std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)> engine(
        spk_engine_create(argv[1], nullptr), spk_engine_destroy);
    require(bool(engine), "create");
    auto* e = engine.get();
    save("capabilities.json", spk_capabilities(e));
    char* raw = nullptr;
    auto record = [&](bool ok, const char* file) {
        std::unique_ptr<char, decltype(&spk_string_free)> text(raw, spk_string_free);
        raw = nullptr;
        require(ok, file);
        save(file, text.get());
    };
    {
        std::unique_ptr<spk_session, decltype(&spk_session_release)> session(
            spk_open(e, &image, recipe.c_str(), &raw), spk_session_release);
        record(bool(session), "open.json");
        auto* s = session.get();
        record(spk_get_params(s, &raw) == SPK_OK, "before.json");
        save("fresh.json", spk_memory_report(e));
        Frame f;
        auto& r = f.value;
        require(spk_render(s, "full", &r) == SPK_OK, "render");
        require(r.texture && r.rgba16 && r.width == w && r.height == h && r.row_stride_px == w &&
                !r.negative_was_cached && !r.reprint && r.progress_id[0] == 'p', "frame");
        save("held.json", spk_memory_report(e));
        record(spk_progress(s, r.progress_id, &raw) == SPK_OK, "progress.json");
        save("progress_id", r.progress_id);
        record(spk_get_params(s, &raw) == SPK_OK, "after.json");
        std::vector<uint16_t> packed;
        for (std::size_t row = 0; row < h; ++row) {
            const auto* start = r.rgba16 + row * r.row_stride_px * 4;
            packed.insert(packed.end(), start, start + w * 4);
        }
        store("packed.u16", packed.data(), packed.size() * sizeof(uint16_t));
        require(!spk_device_lost(e), "lost while rendering");
    }
    save("closed.json", spk_memory_report(e));
    require(!spk_device_lost(e), "lost on close");
    engine.reset();
    std::cout << "{\"api\":\"spk_render\",\"tier\":\"full\",\"code\":0}\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
