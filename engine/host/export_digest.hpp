#pragma once

#include <cstddef>
#include <cstdio>
#include <string>

namespace spkhost {

struct ExportDigest {
    size_t bytes = 0;
    std::string sha256;
};

// Inspect only the writer's open temporary file, before it becomes visible
// under the destination name. A later read of that path may see another file.
bool digest_export(std::FILE* file, ExportDigest& digest, std::string& error);

}  // namespace spkhost
