// Only in an isolated directory of the registered seven synthetic cases or the eight-case grid.
#include "io/raw_camera.hpp"
#include <algorithm>
#include <cstdio>
#include <memory>
#include <string>

template<size_t N>
static bool field(const char (&v)[N]) {
    const char* end=std::find(v,v+N,'\0');
    if (end==v+N) return false;
    std::putchar('\t');
    for (auto p=v;p!=end;++p) std::printf("%02x",static_cast<unsigned char>(*p));
    return true;
}

int main(int argc, char** argv) {
    bool grid = argc == 2 && std::string(argv[1]) == "--grid";
    if (argc != 1 && !grid) return 2;
    std::printf("%s\n", LibRaw::version());
    for (unsigned i = grid ? 0 : 1; i <= 7; ++i) {
#if defined(CR_CAMERA_PLAIN_READER)
        auto reader=std::make_unique<LibRaw>();
#else
        auto reader=std::make_unique<spk::io::detail::CameraLibRaw>();
#endif
        std::string name = "0" + std::to_string(i);
        if (grid) {
            name.clear();
            for (unsigned mask : {4u, 2u, 1u}) name.push_back(i & mask ? '1' : '0');
        }
        name += ".dng";
        int status=reader->open_file(name.c_str());
        std::printf("%u\t%d",i,status);
        if (!status) {
            const auto& id=reader->imgdata.idata;
            if (!field(id.make) || !field(id.model) || !field(id.normalized_make)
                || !field(id.normalized_model))
                return 3;
        }
        std::putchar('\n');
        std::fflush(stdout);
    }
}
