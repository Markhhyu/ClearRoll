#include "export_digest.hpp"

#include <array>
#include <limits>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <bcrypt.h>
#else
#include <openssl/evp.h>
#endif

namespace spkhost {
namespace {

using Digest = std::array<unsigned char, 32>;

class Sha256 {
public:
    Sha256() = default;
    Sha256(const Sha256&) = delete;
    Sha256& operator=(const Sha256&) = delete;

#ifdef _WIN32
    ~Sha256() {
        if (hash_) BCryptDestroyHash(hash_);
        if (algorithm_) BCryptCloseAlgorithmProvider(algorithm_, 0);
    }
    bool start() {
        return BCryptOpenAlgorithmProvider(&algorithm_, BCRYPT_SHA256_ALGORITHM, nullptr, 0) >= 0 &&
               BCryptCreateHash(algorithm_, &hash_, nullptr, 0, nullptr, 0, 0) >= 0;
    }
    bool update(unsigned char* data, size_t count) {
        return BCryptHashData(hash_, data, static_cast<ULONG>(count), 0) >= 0;
    }
    bool finish(Digest& result) {
        return BCryptFinishHash(hash_, result.data(), static_cast<ULONG>(result.size()), 0) >= 0;
    }
private:
    BCRYPT_ALG_HANDLE algorithm_ = nullptr;
    BCRYPT_HASH_HANDLE hash_ = nullptr;
#else
    ~Sha256() { EVP_MD_CTX_free(context_); }
    bool start() { return context_ && EVP_DigestInit_ex(context_, EVP_sha256(), nullptr) == 1; }
    bool update(unsigned char* data, size_t count) {
        return EVP_DigestUpdate(context_, data, count) == 1;
    }
    bool finish(Digest& result) {
        unsigned int length = 0;
        return EVP_DigestFinal_ex(context_, result.data(), &length) == 1 && length == result.size();
    }
private:
    EVP_MD_CTX* context_ = EVP_MD_CTX_new();
#endif
};

}  // namespace

bool digest_export(std::FILE* file, ExportDigest& digest, std::string& error) {
    digest = {};
    // TIFF and EXR encoders can seek back and fill headers. Only the final
    // byte sequence (including metadata) describes what will be delivered.
    auto fail = [&]() {
        error = "cannot verify encoded output before commit";
        return false;
    };
    Sha256 hasher;
    if (std::ferror(file) || std::fflush(file) || std::fseek(file, 0, SEEK_SET) || !hasher.start())
        return fail();
    std::array<unsigned char, 64 * 1024> buffer;
    size_t length = 0;
    while (const auto n = std::fread(buffer.data(), 1, buffer.size(), file)) {
        if (length > (std::numeric_limits<size_t>::max)() - n || !hasher.update(buffer.data(), n))
            return fail();
        length += n;
    }
    Digest hash;
    if (!length || std::ferror(file) || !std::feof(file) || !hasher.finish(hash)) return fail();
    constexpr char hex[] = "0123456789abcdef";
    digest.bytes = length;
    digest.sha256.resize(hash.size() * 2);
    for (size_t i = 0; i < hash.size(); ++i) {
        digest.sha256[2 * i] = hex[hash[i] >> 4];
        digest.sha256[2 * i + 1] = hex[hash[i] & 15];
    }
    return true;
}

}  // namespace spkhost
