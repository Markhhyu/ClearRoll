// platform.hpp -- the few things the host does differently on Windows.
//
// Every path on the wire is UTF-8 (HOST-PROTOCOL.md §1). On Windows a
// std::filesystem::path built from a narrow string would be read in the ANSI
// code page, so a photograph in a folder named in Chinese would not open;
// `utf8_path` goes through char8_t, which the standard defines as UTF-8, and
// every file below is opened through that path (wide Win32 APIs underneath).
#pragma once

#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <functional>
#include <string>
#include <vector>

namespace spkhost {

std::filesystem::path utf8_path(const std::string& utf8);
std::string path_utf8(const std::filesystem::path& path);

// stdin/stdout in binary mode (Windows translates \n otherwise).
void set_binary_stdio();

// fopen on a path, wide on Windows.
std::FILE* open_file(const std::filesystem::path& path, const char* mode);

bool read_file(const std::filesystem::path& path, std::vector<uint8_t>& out, std::string& error);

// A local file identity and change stamp. Empty when the filesystem cannot
// supply an identity, so callers can bypass persistent caches safely.
std::string source_file_revision(const std::filesystem::path& path);

// Writes `bytes` to a hidden sibling `.<name>.partial-<pid>-<n>` and renames
// it into place, so a file lands whole or not at all (ARCHITECTURE §7.8).
// The writer may seek and read the exclusively created binary update stream.
// Refuses an existing destination unless `overwrite`.
bool write_file_atomic(const std::filesystem::path& path, const std::vector<uint8_t>& bytes,
                       bool overwrite, std::string& error, bool* destination_exists = nullptr);
bool write_file_atomic(const std::filesystem::path& path,
                       const std::function<bool(std::FILE*, std::string&)>& writer,
                       bool overwrite, std::string& error, bool* destination_exists = nullptr);

unsigned hardware_threads();

// Image decodes of a multi-megabyte JPEG must not sit in the process heap.
// A 49 MB file expanded to float left the CRT heap fragmented on Windows and
// the next RAW decode in the same process slowed from ~0.6 s to several
// seconds. Allocations of 1 MiB or more come from the OS (VirtualAlloc /
// mmap) and are released all the way back; smaller ones stay on malloc.
// Every pointer from host_image_alloc is freed with host_image_free.
void* host_image_alloc(size_t bytes);
void* host_image_realloc(void* ptr, size_t bytes);
void host_image_free(void* ptr);

// The command line as UTF-8 (on Windows from GetCommandLineW, since argv is
// in the ANSI code page there).
std::vector<std::string> utf8_args(int argc, char** argv);

// The directory holding the running executable.
std::filesystem::path executable_dir(const char* argv0);

// Sets an environment variable for this process.
void set_env(const char* name, const std::string& value);

}  // namespace spkhost
