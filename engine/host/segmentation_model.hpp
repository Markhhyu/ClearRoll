// segmentation_model.hpp -- on-demand neural subject segmentation for the host.
//
// The host's local adjustments need a subject matte that follows a person or
// object, not just the frame's colour statistics.  A small ONNX model is run
// through onnxruntime.dll when the first subject layer is used; the library is
// loaded from the application's host resource directory, so the host still
// starts (and falls back to the colour matte) when the optional model is not
// installed.
//
// On Windows the session prefers DirectML when that entry point is exported
// (the DirectML build of ONNX Runtime), then CUDA, and otherwise the CPU
// provider. SPEKTRALAB_ORT_EP=cpu|dml|cuda|auto selects one. Intra-op threads
// follow the logical CPU count, or SPEKTRALAB_ORT_THREADS.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace spkhost {

/// Records where the optional runtime and model live.  Safe to call once at
/// startup; loading is deferred until the first prediction.
void configure_subject_segmenter(const std::string& resources_dir);

/// True after a model has been loaded successfully.
bool subject_segmenter_available();

/// Why the last load/prediction failed, for the host log and diagnostics.
const std::string& subject_segmenter_status();

/// Predicts a subject probability map from a linear-light RGB frame.  The
/// output is row-major, `probability.size() == pw * ph`, in [0, 1].  Returns
/// false (and fills `error`) when the runtime or model cannot be used; callers
/// keep their existing matte in that case.  Never throws.
bool predict_subject_probability(const float* linear_rgb, uint32_t width, uint32_t height,
                                 std::vector<float>& probability, uint32_t& pw, uint32_t& ph,
                                 std::string& error, bool encoded_srgb = false);

}  // namespace spkhost
