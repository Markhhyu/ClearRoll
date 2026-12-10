#include "ai/ort_session.hpp"

#include <array>
#include <iostream>

int main(int argc, char** argv) {
    if (argc != 2 && argc != 3) return 2;
    spkhost::ai::OrtSessionConfig config;
    config.model_path = argv[1];
    if (argc == 3) config.runtime_dir = argv[2];
    config.intra_threads = 1;
    config.ep_request = "cpu";
    config.allow_fallback = false;

    spkhost::ai::OrtSessionWrapper session;
    std::string error;
    if (!session.open(config, error)) {
        std::cerr << error << '\n';
        return 1;
    }
    const std::array<float, 3> input = {0.25f, -0.5f, 1.5f};
    const std::vector<int64_t> shape = {1, 3};
    std::vector<float> output;
    std::vector<int64_t> output_shape;
    if (!session.run_single_float(input.data(), input.size(), shape.data(), shape.size(), output, &output_shape, error)) {
        std::cerr << error << '\n';
        return 1;
    }
    if (output_shape != shape || output != std::vector<float>(input.begin(), input.end()) || session.provider() != "CPU") {
        std::cerr << "Unexpected identity model output or execution provider\n";
        return 1;
    }
    std::cout << "ONNX Runtime " << session.ort_version() << " loaded from " << session.dll_path()
              << ": CPU identity inference matched all three float samples\n";
}
