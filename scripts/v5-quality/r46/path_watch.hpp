// Test-only. The two hooks run only when the corresponding native branch is ready.
#include <cstdlib>

namespace {
void* table_slot = nullptr;
void* hue_slots[3]{};
unsigned visits = 0;

bool enabled(char option) {
    const char* arm = std::getenv("R46_ARM");
    check(arm && arm[0] && !arm[1], "missing route");
    ++visits;
    return arm[0] != option;
}
} // namespace

extern "C" bool r46_table(void* lut) {
    table_slot = lut;
    return enabled('F');
}

extern "C" bool r46_hue(void* layers, void* gamut, void* map) {
    hue_slots[0] = layers;
    hue_slots[1] = gamut;
    hue_slots[2] = map;
    return enabled('E');
}

namespace {
struct RouteWatch final : Watch {
    using Watch::Watch;
    Buffer* table = nullptr;
    Buffer* negative = nullptr;
    Buffer* scan = nullptr;

    BufferRef upload_lut_3d(const float* data, size_t count, uint32_t side,
                            std::string& e) override {
        auto ref = out.upload_lut_3d(data, count, side, e);
        if (side == 65) {
            check(!table && ref && count == 65*65*65*3, "65-cube upload");
            table = ref.get();
            save("table", std::vector<float>(data, data+count));
        }
        return ref;
    }

    bool dispatch(const char* name, const std::vector<Arg>& a, size_t size,
                  std::string& e) override {
        if (!printing) return Watch::dispatch(name, a, size, e);
        const std::string op(name);
        auto tap = [&](size_t slot, const char* key, size_t count = n*3) {
            save(key, readback(out, a.at(slot).buffer, count));
        };
        auto bytes = [&](size_t slot, size_t count) {
            const auto& arg = a.at(slot);
            check(arg.bytes && !arg.buffer && arg.size == count*4, "inline parameters");
            return arg.bytes;
        };
        auto meta = [&](size_t slot, size_t count) {
            std::vector<uint32_t> m(count);
            std::memcpy(m.data(), bytes(slot, count), count*4);
            check(m[0] == n, "dimensions");
            return m;
        };
        auto params = [&](size_t slot, const char* key, size_t count) {
            std::vector<float> p(count);
            std::memcpy(p.data(), bytes(slot, count), count*4);
            save(key, p);
        };
        bool lut = op == "spk_minilab" || op == "spk_minilab_image";
        check(out.flush(e), "before print read");
        if (lut || op == "spk_print_expose_develop") negative = a.at(0).buffer;
        if (lut) {
            auto m = meta(5, 4);
            check(a.size() == 13 && m[1] == 81 && m[2] > 1 && m[3] == 65 &&
                  table && a.at(9).buffer == table && table_slot == table &&
                  out.is_sampled_lut(table) == (op == "spk_minilab_image"), "table binding");
            params(4, "rest", 6);
            params(10, "lo", 3);
            params(11, "inv_span", 3);
            tap(0, "negative");
        } else if (op == "spk_spectral_epilogue") {
            scan = a.at(6).buffer;
        } else if (op == "spk_negative_hue") {
            check(a.size() == 8 && meta(6, 5) == std::vector<uint32_t>{n,1024,120,48,160} &&
                  negative && scan && a.at(0).buffer == negative && a.at(1).buffer == scan &&
                  a.at(2).buffer == hue_slots[0] && a.at(4).buffer == hue_slots[1] &&
                  a.at(5).buffer == hue_slots[2], "hue binding");
            tap(0, "hue_negative");
            tap(1, "hue_input");
            tap(3, "hue_params", 60);
        } else if (op == "spk_xyz_to_rgb_cam16") {
            auto m = meta(5, 4);
            check(a.size() == 8 && m[1] && m[2] && m[1] <= 4096 && m[2] <= 4096, "CAM16");
            save("cam", m);
            tap(0, "view_input");
            tap(1, "m2x", 9);
            tap(2, "m2r", 9);
            tap(3, "cmax", size_t(m[1])*m[2]);
            tap(4, "constants", 22);
            tap(7, "xyz_matrix", 9);
        } else if (op == "spk_cctf_encode_matrix") {
            tap(1, "matrix", 9);
        }
        if (!Watch::dispatch(name, a, size, e)) return false;
        if (lut) tap(12, "cmy");
        if (op == "spk_negative_hue") tap(7, "hue_output");
        return true;
    }

    void finish(bool observed, bool left, Json& record) {
        check(visits == 1 && (left ? table_slot && !hue_slots[0] :
              !table_slot && hue_slots[0] && hue_slots[1] && hue_slots[2]), "route readiness");
        record.set("ready", Json(std::string(left ? "table" : "hue")));
        if (!observed) return;
        if (left) {
            check(table == table_slot, "uploaded LUT");
        } else {
            check(!table, "unexpected table");
            const size_t counts[] = {1024*3*2, 120*48, 160*160*2};
            const char* keys[] = {"layers", "gamut", "map"};
            for (int i = 0; i < 3; ++i)
                save(keys[i], readback(out, static_cast<Buffer*>(hue_slots[i]), counts[i]));
        }
    }
};
} // namespace
