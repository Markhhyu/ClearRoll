// Host-independent check on the same linked RAW library, no image output.
#include "io/raw_decoder.hpp"
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <tuple>
#include <utility>

using Plane = spk::io::UnpackedBayerRaw;
using Path = std::filesystem::path;

static bool read_plane(const Path& file, const char* mode, Plane& out) {
    if (_putenv_s("CLEARROLL_J641_RAW", mode)) throw std::runtime_error("env");
    std::string error;
    bool supported = false;
    return spk::io::unpack_bayer_raw(file, nullptr, true, false, supported, out, error) && supported;
}

static auto fields(const Plane& p) {
    return std::tie(p.width,p.height,p.output_width,p.output_height,p.flip,p.cfa,p.black,p.white,
                    p.inv_span,p.scale,p.wb_norm,p.as_shot_wb,p.camera_to_output,p.exposure_restore,
                    p.headroom,p.half_size,p.bayer,p.clipped_pixels);
}

int main(int argc, char** argv) try {
    if (argc != 4) return 2;
    const Path folder(argv[1]);
    if (_putenv_s("CLEARROLL_J641_DIR", argv[2])) return 3;
    for (const char* name : {"A.arw","B.arw","C.arw"}) {
        Plane reference;
        if (!read_plane(folder/name,"",reference) || reference.bayer.empty()) return 4;
        for (const char* mode : {"parallel","active","load"}) {
            Plane actual;
            if (!read_plane(folder/name,mode,actual) || fields(actual)!=fields(reference)) return 5;
        }
        if (*name=='A') {
            for (const char* mode : {"","parallel","active"}) {
                Plane damaged;
                const bool ok=read_plane(argv[3],mode,damaged);
                std::cout << "tail " << (mode[0]?mode:"native") << " " << ok << " "
                          << (ok && fields(damaged)==fields(reference)) << "\n";
            }
        }
    }
    std::cout << "OK 9 pairs\n";
    return 0;
} catch (...) {
    return 6;
}
