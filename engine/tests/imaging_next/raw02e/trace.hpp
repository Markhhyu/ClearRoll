// Research only. First full-frame render, fixed sparse coordinates, native units.
#pragma once
#include <cstdlib>
#include <fstream>
#include <string>
#include <vector>

namespace raw02e {
// A disposable host owns one source. Ignore internal stock calibration planes.
inline unsigned full_w = 0, full_h = 0;
template<class I>
inline bool full(const I& image) {
    return full_w && image.w == full_w && image.h == full_h;
}
inline std::string target(const char* key) {
    const char* d = std::getenv("RAW02E_OUT");
    if (!d || !*d) return {};
    std::string path = std::string(d) + "/" + key;
    return std::ifstream(path).good() ? std::string() : path;
}

template<class T>
inline bool record(const char* key, const T* data, size_t length, std::string& error) {
    auto path = target(key);
    if (path.empty()) return true;
    std::ofstream file(path, std::ios::binary);
    file.write(reinterpret_cast<const char*>(data), length * sizeof(T));
    file.close();
    if (file) return true;
    error = "raw02e: failed to write diagnostic";
    return false;
}

template<class G, class I>
inline bool grid(G* gpu, const I& image, const char* key, std::string& error) {
    if (target(key).empty() || !full(image)) return true;
    if (!image.valid() || image.c != 3 || image.w < 16 || image.h < 16) {
        error = "raw02e: unexpected image layout";
        return false;
    }
    std::vector<float> all(image.elements()), data;
    if (!gpu->read(image.buf.get(), 0, all.data(), image.bytes(), error)) return false;
    const unsigned wh[] = {image.w, image.h};
    const std::string meta = std::string(key) + ".wh";
    if (!record(meta.c_str(), wh, 2, error)) return false;
    for (unsigned y = 8; y < image.h; y += 16)
        for (unsigned x = 8; x < image.w; x += 16) {
            size_t i = (size_t(y) * image.w + x) * 3;
            data.insert(data.end(), &all[i], &all[i] + 3);
        }
    return record(key, data.data(), data.size(), error);
}

template<class B>
inline bool mosaic(const B& in, std::string& error) {
    if (target("bayer").empty()) return true;
    std::vector<unsigned short> data;
    for (unsigned y = 8; y + 1 < in.height; y += 16)
        for (unsigned x = 8; x + 1 < in.width; x += 16)
            for (unsigned j = 0; j < 2; ++j)
                for (unsigned i = 0; i < 2; ++i)
                    data.push_back(in.bayer[(size_t(y) + j) * in.width + x + i]);
    unsigned meta[] = {in.width, in.height, in.cfa[0], in.cfa[1], in.cfa[2], in.cfa[3]};
    return record("layout", meta, 6, error) && record("bayer", data.data(), data.size(), error);
}
} // namespace raw02e
