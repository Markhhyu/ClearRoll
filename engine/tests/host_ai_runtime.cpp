// host_ai_runtime.cpp -- unit tests for AiRuntime, OrtSessionWrapper helpers,
// and the Phase-2 InpaintWorkerClient contract without requiring a GPU or .onnx file.

#include "ai/ai_runtime.hpp"
#include "ai/inpaint_worker_client.hpp"
#include "ai/ort_session.hpp"

#include <chrono>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

void require(bool ok, const char* msg) {
    if (!ok) throw std::runtime_error(msg);
}

void test_normalize_ep() {
    using spkhost::ai::OrtSessionWrapper;
    require(OrtSessionWrapper::normalize_ep("cpu") == "cpu", "cpu ep");
    require(OrtSessionWrapper::normalize_ep("DML") == "dml", "DML uppercase");
    require(OrtSessionWrapper::normalize_ep("CuDa") == "cuda", "CUDA mixed case");
    require(OrtSessionWrapper::normalize_ep("auto") == "auto", "auto ep");
    require(OrtSessionWrapper::normalize_ep("unknown") == "auto", "unknown ep fallback");
}

void test_runtime_task_lifecycle() {
    using namespace spkhost::ai;
    auto& rt = AiRuntime::instance();
    rt.configure_resources("C:/nonexistent-resources");

    AiModelSpec seg;
    seg.task = "subject-segmentation";
    seg.model_path = "isnet.onnx";
    seg.backend = "onnx";
    seg.precision = "fp16";
    seg.pack_id = "app.clearroll.model.isnet";

    AiModelSpec lama;
    lama.task = "inpaint-fast";
    lama.model_path = "big-lama-fp16.onnx";
    lama.backend = "onnx";
    lama.precision = "fp16";
    lama.pack_id = "app.clearroll.model.big-lama";

    rt.apply_models_config({seg, lama});
    require(rt.has_task_model("subject-segmentation"), "subject task registered");
    require(rt.has_task_model("inpaint-fast"), "inpaint-fast task registered");
    require(rt.task_model_path("inpaint-fast") == "big-lama-fp16.onnx", "inpaint-fast path");

    const spk::Json caps = rt.capabilities_json();
    require(caps.at("configured_tasks").items().size() == 2, "two configured tasks");
    require(!caps.at("smart_worker_configured").as_bool(), "smart worker not configured");

    const spk::Json status = rt.status_json();
    require(status.at("tasks").has("subject-segmentation"), "status lists subject task");
    require(status.at("tasks").has("inpaint-fast"), "status lists inpaint-fast task");
    require(status.at("tasks").at("inpaint-fast").at("precision").as_string() == "fp16", "precision stored");
    require(status.at("idle_timeout_secs").as_double() >= 1.0, "idle timeout present");

    // Reconcile omitting subject-segmentation clears it cleanly.
    rt.apply_models_config({lama});
    require(!rt.has_task_model("subject-segmentation"), "omitted task cleared");
    require(rt.has_task_model("inpaint-fast"), "retained task still active");

    require(!rt.unload_task("inpaint-fast"), "unopened session unload returns false");
    require(rt.unload_idle(std::chrono::seconds(0)) == 0, "idle unload with 0 opened sessions");
    require(rt.unload_all() == 0, "unload_all idempotent");

    rt.apply_models_config({});
    require(!rt.has_task_model("inpaint-fast"), "all tasks cleared");
}

void test_smart_worker_stub() {
    using namespace spkhost::ai;
    InpaintWorkerClient client;
    require(!client.is_configured(), "initially unconfigured");
    require(!client.is_running(), "initially not running");

    InpaintRoiRequest bad_dims;
    InpaintRoiResult out;
    std::string err;
    require(!client.run_inpaint(bad_dims, out, err), "rejects 0x0 ROI");
    require(!err.empty(), "bad dims error present");

    InpaintRoiRequest req;
    req.width = 4;
    req.height = 4;
    req.rgb_srgb.assign(4 * 4 * 3, 0.5f);
    req.mask.assign(4 * 4, 255);
    err.clear();
    require(!client.run_inpaint(req, out, err), "unconfigured worker fails gracefully");
    require(err.find("not installed") != std::string::npos, "expected 'not installed' error");

    client.configure("C:/does-not-exist/sd-worker.exe", "C:/does-not-exist/model.gguf");
    require(!client.is_configured(), "missing files keep configured false");
    const spk::Json st = client.status_json();
    require(!st.at("configured").as_bool(), "status configured false");
    require(!st.at("running").as_bool(), "status running false");
}

}  // namespace

int main() {
    try {
        test_normalize_ep();
        test_runtime_task_lifecycle();
        test_smart_worker_stub();
        std::cout << "host_ai_runtime tests passed\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "host_ai_runtime test failed: " << ex.what() << "\n";
        return 1;
    }
}
