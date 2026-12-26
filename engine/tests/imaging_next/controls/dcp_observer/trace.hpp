// Offline synthetic-only observer declarations. Never linked into the product.
#pragma once
#include <cstddef>
#include <cstdint>

namespace raw04 {
enum class Hit {
    Cpu, Tile, Dual, Lens, Opcodes, Rcd, Malvar, Hue, Look, Staged, Lazy
};

void hit(Hit what);
void interpolation(const char* name);
void dispatch(const char* name);
bool dispatched(bool status, const char* name);
void prepared(bool changes);
void stage(const char* source_name);
void bytes(const char* key, const float* src, std::size_t count);
void bayer(const float* wb, const float* mat, bool half, bool headroom);
void parameters(const float* black,const float* scale,const float* white,float restore,int flip,const std::uint8_t* cfa);
void upload(const float* data,std::size_t count,int flip,std::uint32_t cfa);
void installed(unsigned long long revision, bool gpu_enabled, bool bayer_installed,
               int version, unsigned w, unsigned h, bool half, bool headroom,
               const char* profile, const float* cpu_wb, const float* cpu_matrix,
               unsigned warnings);
struct Checkpoint {
    unsigned long long rev;
    unsigned installed;
    unsigned staged;
};
Checkpoint checkpoint(unsigned long long revision);
void missing(Checkpoint before, unsigned long long revision);
}  // namespace raw04
