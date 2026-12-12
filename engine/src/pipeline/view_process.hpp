#pragma once
#include "view.hpp"
#include "look_lut.hpp"
#include "image.hpp"

namespace spk::view {
struct GeometryStep {
    uint32_t width, height, turns, flips;
    std::array<float, 7> parameters;
    bool resize = false;
};

struct GeometryPlan {
    uint32_t width, height;
    std::vector<GeometryStep> steps;
};

struct PackedLocalLayers {
    std::vector<float> layers;
    std::vector<float> masks;
};

// Shared by the native view and the WebGPU viewport plan.
GeometryPlan prepare_geometry(uint32_t width, uint32_t height, const Request& request);
// Packs one layer per `stride` floats. PV2 uses the stride the single-source
// shader declares (32, which carries opacity, monochrome and the range
// restrictions); the encoded path keeps its original 24-float layout so a
// PV1 photograph renders exactly the pixels it did before WP-3C.
PackedLocalLayers pack_local_layers(const std::vector<LocalLayer>& layers, bool linear);

// The engine owns both input and transform data. This routine never uploads an
// image: only uniforms, the curve LUT and small colour-management tables.
// PV1 accepts packed RGBA16 (c=2) or encoded RGB float32 (c=3) for No Film.
// PV2 accepts working-linear RGB float32 and encodes once at target delivery.
bool process(gpu::Gpu* gpu, const Image& print, const Request& request,
             const Json& transform, const float* cmax, uint32_t cmax_count,
             Result& result, std::string& error,
             const gpu::BufferRef& di_lut = {}, uint32_t di_lut_size = 0,
             Image* device_output = nullptr, const Lut3DNode* look = nullptr);
}
