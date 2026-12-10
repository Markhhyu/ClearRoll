// The one translation unit that compiles the vendored stb implementations
// (engine/third_party/stb, public domain / MIT).
#include "platform.hpp"
#define STBI_MALLOC(sz) spkhost::host_image_alloc(sz)
#define STBI_REALLOC(p, nsz) spkhost::host_image_realloc(p, nsz)
#define STBI_FREE(p) spkhost::host_image_free(p)
#ifdef _WIN32
#define STBI_WINDOWS_UTF8
#define STBIW_WINDOWS_UTF8
#endif
#define STB_IMAGE_IMPLEMENTATION
#define STBI_NO_GIF
#define STBI_NO_PSD
#define STBI_NO_PIC
#define STBI_NO_PNM
#define STBI_NO_HDR
#define STBI_NO_TGA
#include "stb_image.h"

#define STB_IMAGE_WRITE_IMPLEMENTATION
#include "stb_image_write.h"
