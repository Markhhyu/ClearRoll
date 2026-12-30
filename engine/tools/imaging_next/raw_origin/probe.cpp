#include "origin.hpp"
#include "observer.inc"
#include "sha256.hpp"

#include <fstream>

namespace {
bool frozen_input() {
    // Membership only. Neither the input digest nor the matched index is passed to the decoder.
    static constexpr std::string_view allowed[]{
#include "allow.inc"
    };
    if (!std::filesystem::is_regular_file(std::filesystem::symlink_status(source))) return false;
    const auto n = std::filesystem::file_size(source);
    if (n == 0 || n > 8192) return false;
    std::ifstream file(source, std::ios::binary);
    std::vector<std::uint8_t> bytes(n);
    if (!file.read(reinterpret_cast<char*>(bytes.data()), n) || file.peek() != EOF) return false;
    return std::binary_search(std::begin(allowed), std::end(allowed), rawprobe::sha256_hex(bytes));
}

void observe_origin() {
    const auto& v = raw_origin::receipt;
    std::cout << R"(,"origin":{"active":)";
    array(v.active);
    std::cout << R"(,"landed":)";
    array(v.landed);
    std::cout << R"(,"selection":)";
    array(v.selection);
    std::cout << R"(,"layout":)";
    array(v.layout);
    std::cout << R"(,"ifd_black":)";
    array(v.ifd_black);
    std::cout << R"(,"parsed_black":)";
    array(v.parsed_black);
    std::cout << R"(,"unpack_black":)";
    array(v.unpack_black);
    std::cout << R"(,"ifd_filters":)" << v.ifd_filters << R"(,"fc":)";
    array(v.fc);
    std::cout << R"(,"delta":)";
    array(raw_origin::delta);
    std::cout << '}';
}
}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 2) return 2;
        bind_parent(static_cast<unsigned>(std::stoul(argv[1])));
        if (!frozen_input()) throw std::runtime_error("outside frozen synthetic inputs");
        std::cout << std::setprecision(17) << R"({"version":)" << std::quoted(LibRaw::version());
        observe_production();
        observe_origin();
        std::cout << "}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        if (raw_origin::observed) {
            std::cout << R"(,"rejected":true)";
            observe_origin();
            std::cout << "}\n";
        }
        return 1;
    }
}
