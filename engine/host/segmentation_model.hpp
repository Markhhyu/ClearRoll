// segmentation_model.hpp -- on-demand neural subject segmentation for the host.
//
// The host's local adjustments need a subject matte that follows a person or
// object, not just the frame's colour statistics.  A small ONNX model is run
// through onnxruntime.dll when the first subject layer is used; the library is
// loaded from the application's host resource directory, so the host still
// starts (and falls back to the colour matte) when the optional model is not
// installed.
//
// On Windows the session prefers DirectML when onnxruntime.dll exports it (the
// DirectML build ships with DirectML.dll beside it), then CUDA, and otherwise
// the CPU provider inside the same DLL. DirectML is registered with memory
// pattern disabled and sequential execution; a failed session or a failed
// first run falls back to CPU. SPEKTRALAB_ORT_EP=cpu|dml|cuda|auto selects the
// attempt (auto is the default). SPEKTRALAB_ORT_DIR, when set, is the directory
// that contains onnxruntime.dll and DirectML.dll. Intra-op threads follow the
// logical CPU count, or SPEKTRALAB_ORT_THREADS.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "subject_outcome.hpp"

namespace spkhost {

/// Records where the optional runtime and model live.  Safe to call once at
/// startup; loading is deferred until the first prediction.
void configure_subject_segmenter(const std::string& resources_dir);

/// Sets or clears an explicit ONNX model path (for example, from an installed
/// L1 `model` pack) and resets any cached session so the next prediction loads it.
void configure_subject_segmenter_model(const std::string& model_path);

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

/// Same as predict_subject_probability, also reporting what produced this
/// attempt (fresh Run, verified prediction-cache hit, or the failure reason).
/// `outcome` is filled even when the call fails; its model field is always a
/// safe kind (isnet | birefnet | custom | unknown), never a filesystem path.
bool predict_subject_probability_with_outcome(const float* linear_rgb, uint32_t width, uint32_t height,
                                              std::vector<float>& probability, uint32_t& pw, uint32_t& ph,
                                              std::string& error, bool encoded_srgb,
                                              SubjectOutcome& outcome);

/// One ISNet session that does not use the process-wide segmenter, so a tool
/// can run the CPU provider and DirectML on the same pixels. `ep` is
/// cpu, dml, cuda or auto. When `fallback` is false, a GPU provider that
/// cannot be created or whose first run fails is an error rather than a CPU
/// session. `runtime_dir` empty uses SPEKTRALAB_ORT_DIR and then the usual
/// search next to `resources_dir`. Not safe to share across threads.
struct SubjectEpSession;

bool subject_ep_open(SubjectEpSession** session, const std::string& resources_dir,
                     const std::string& runtime_dir, const std::string& ep, bool fallback,
                     std::string& error);
void subject_ep_close(SubjectEpSession* session);
const char* subject_ep_provider(const SubjectEpSession* session);
const char* subject_ep_status(const SubjectEpSession* session);
const char* subject_ep_runtime(const SubjectEpSession* session);

/// The 1024×1024 NCHW tensor the model consumes. Independent of which provider
/// will run it, so a benchmark prepares once and times only the runs.
bool subject_ep_prepare(const float* rgb, uint32_t width, uint32_t height, bool encoded_srgb,
                        std::vector<float>& prepared, std::string& error);

/// One ORT Run of a tensor from `subject_ep_prepare`, plus the mask
/// normalisation the editor uses. When the session was opened with fallback
/// and this is a GPU provider, a failed or non-finite run is retried once on
/// CPU and the provider string changes.
bool subject_ep_execute(SubjectEpSession* session, std::vector<float>& prepared,
                        std::vector<float>& probability, std::string& error);

}  // namespace spkhost
