// CPU-only identity probe for the frozen 21-row synthetic table.
// Link the stock library. Do not create a rendering context or load any image.
#include "camera_ssf.hpp"

#include <iostream>
#include <string>

int main() {
    std::string hint;
    unsigned row = 0;
    while (std::getline(std::cin, hint)) {
        if (++row > 21 || hint.size() > 64 ||
            hint.find_first_of("\t\r") != std::string::npos) return 2;
        const std::string id = spk::match_camera_ssf_from_exif("", hint);
        std::cout << row << '\t' << hint.size() << '\t' << hint << '\t' << id.size() << '\t'
                  << id << '\n';
    }
    std::cout.flush();
    return std::cin.eof() && !std::cin.bad() && row == 21 && std::cout.good() ? 0 : 3;
}
