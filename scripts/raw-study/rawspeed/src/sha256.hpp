#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace rawprobe {

// Small self-contained SHA-256 so the probe has no crypto dependency.
inline std::string sha256_hex(const std::uint8_t* data, std::size_t size) {
  static constexpr std::array<std::uint32_t, 64> k = {
      0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
      0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
      0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
      0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
      0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
      0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
      0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
      0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
      0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
      0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
      0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};

  std::array<std::uint32_t, 8> h = {0x6a09e667, 0xbb67ae85, 0x3c6ef372,
                                    0xa54ff53a, 0x510e527f, 0x9b05688c,
                                    0x1f83d9ab, 0x5be0cd19};
  auto rotr = [](std::uint32_t x, unsigned n) {
    return (x >> n) | (x << (32u - n));
  };
  auto compress = [&](const std::uint8_t* block) {
    std::array<std::uint32_t, 64> w{};
    for (int i = 0; i < 16; ++i) {
      w[static_cast<std::size_t>(i)] =
          (std::uint32_t(block[i * 4]) << 24) |
          (std::uint32_t(block[i * 4 + 1]) << 16) |
          (std::uint32_t(block[i * 4 + 2]) << 8) |
          std::uint32_t(block[i * 4 + 3]);
    }
    for (int i = 16; i < 64; ++i) {
      const auto s0 = rotr(w[static_cast<std::size_t>(i - 15)], 7) ^
                      rotr(w[static_cast<std::size_t>(i - 15)], 18) ^
                      (w[static_cast<std::size_t>(i - 15)] >> 3);
      const auto s1 = rotr(w[static_cast<std::size_t>(i - 2)], 17) ^
                      rotr(w[static_cast<std::size_t>(i - 2)], 19) ^
                      (w[static_cast<std::size_t>(i - 2)] >> 10);
      w[static_cast<std::size_t>(i)] =
          w[static_cast<std::size_t>(i - 16)] + s0 +
          w[static_cast<std::size_t>(i - 7)] + s1;
    }
    auto a = h[0], b = h[1], c = h[2], d = h[3];
    auto e = h[4], f = h[5], g = h[6], hh = h[7];
    for (int i = 0; i < 64; ++i) {
      const auto S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const auto ch = (e & f) ^ (~e & g);
      const auto t1 = hh + S1 + ch + k[static_cast<std::size_t>(i)] +
                      w[static_cast<std::size_t>(i)];
      const auto S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const auto maj = (a & b) ^ (a & c) ^ (b & c);
      const auto t2 = S0 + maj;
      hh = g;
      g = f;
      f = e;
      e = d + t1;
      d = c;
      c = b;
      b = a;
      a = t1 + t2;
    }
    h[0] += a;
    h[1] += b;
    h[2] += c;
    h[3] += d;
    h[4] += e;
    h[5] += f;
    h[6] += g;
    h[7] += hh;
  };

  std::size_t offset = 0;
  while (offset + 64 <= size) {
    compress(data + offset);
    offset += 64;
  }
  std::array<std::uint8_t, 128> tail{};
  const std::size_t remaining = size - offset;
  for (std::size_t i = 0; i < remaining; ++i) tail[i] = data[offset + i];
  tail[remaining] = 0x80;
  const std::size_t total = remaining < 56 ? 64 : 128;
  const std::uint64_t bits = std::uint64_t(size) * 8u;
  for (int i = 0; i < 8; ++i)
    tail[total - 1 - static_cast<std::size_t>(i)] =
        static_cast<std::uint8_t>(bits >> (i * 8));
  compress(tail.data());
  if (total == 128) compress(tail.data() + 64);

  static const char* hex = "0123456789abcdef";
  std::string out(64, '0');
  for (std::size_t i = 0; i < 8; ++i) {
    for (int j = 0; j < 4; ++j) {
      const auto byte = static_cast<std::uint8_t>(h[i] >> (24 - j * 8));
      out[i * 8 + static_cast<std::size_t>(j) * 2] = hex[byte >> 4];
      out[i * 8 + static_cast<std::size_t>(j) * 2 + 1] = hex[byte & 15];
    }
  }
  return out;
}

inline std::string sha256_hex(const std::vector<std::uint8_t>& data) {
  return sha256_hex(data.data(), data.size());
}

}  // namespace rawprobe
