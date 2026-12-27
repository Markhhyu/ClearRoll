// T overlay. Buffer lifetimes extend only to the existing WorkingLinear flush.
#pragma once
#include "print_scope.hpp"
#include "gpu/gpu.hpp"
#include <cstdint>

namespace p1 {
using spk::gpu::Buffer;
using spk::gpu::BufferRef;
using spk::gpu::Gpu;
struct Witness;
extern thread_local Witness* frame;

struct Witness {
    static constexpr std::size_t rgb = 320 * 240 * 3 * sizeof(float);
    Gpu* owner;
    Buffer* last;
    Buffer* table = nullptr;
    Buffer* material[16]{};
    std::size_t calls = 0, submitted = 0, flushed = 0;
    struct Plane {
        std::string name;
        BufferRef slot;
        std::size_t bytes;
    };
    std::vector<Plane> pinned;

    Witness(Gpu* gpu, Buffer* first) : owner(gpu), last(first) {
        need(!frame && owner && first && !current.printed && current.group == 'T');
        hold("negative", first, rgb);
        frame = this;
    }
    Witness(const Witness&) = delete;
    ~Witness() { if (frame == this) frame = nullptr; }

    void hold(const std::string& name, Buffer* data, std::size_t n) {
        need(data && n && n <= rgb && owner->size_bytes(data) >= n && pinned.size() < 32);
        for (const auto& x : pinned) need(x.name != name && x.slot.get() != data);
        owner->retain(data);
        pinned.push_back({name, BufferRef(owner, data), n});
    }

    // Called inside the existing dispatch lock. No readback or flush here.
    std::string begin(const char* requested, const char* resolved, const char* variant,
                      std::size_t threads, std::size_t groups_x, std::size_t groups_y,
                      std::size_t bindings, Buffer* input, Buffer* output) {
        need(current.printed && input == last && output && input != output &&
             calls == submitted && calls == flushed && calls < 6);
        for (const auto& plane : pinned) need(plane.slot.get() != output);
        last = output;
        std::string tag = "k" + std::to_string(calls++);
        current.text(tag, std::string(requested) + " " + resolved + " " + variant + " " +
                     std::to_string(threads) + " " + std::to_string(groups_x) + " " +
                     std::to_string(groups_y) + " " + std::to_string(bindings));
        return tag;
    }
    void submit(std::size_t n) {
        // Constant uploads can finish their own zero-dispatch batches.
        if (!n) return;
        need(n == 1 && submitted + 1 == calls && submitted == flushed);
        current.text("s" + std::to_string(submitted++), "1");
    }
    void flush() {
        need(calls == submitted);
        if (flushed == calls) return;
        need(flushed + 1 == calls);
        current.text("f" + std::to_string(flushed++), "1");
    }
    bool collect(Buffer* output, std::string& error) {
        need(frame == this && current.printed && output == last && calls && calls == flushed &&
             calls == submitted);
        frame = nullptr;
        std::vector<unsigned char> tmp(rgb);
        std::size_t total = 0;
        for (const auto& plane : pinned) {
            if (!owner->read(plane.slot.get(), 0, tmp.data(), plane.bytes, error)) return false;
            current.record(plane.name, tmp.data(), plane.bytes);
            total += plane.bytes;
        }
        current.text("read", std::to_string(total));
        pinned.clear();
        return true;
    }
};
} // namespace p1
