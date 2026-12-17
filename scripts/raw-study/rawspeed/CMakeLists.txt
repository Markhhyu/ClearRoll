cmake_minimum_required(VERSION 3.22)
project(rawspeed_probe CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Paths are supplied by build.ps1. Pinned upstream sources stay outside the
# repository in the worktree's sibling out directory.
foreach(var RAWSPEED_SOURCE_DIR RAWSPEED_BUILD_DIR RAWSPEED_LIBRARY
            PUGIXML_LIBRARY ZLIB_LIBRARY LIBRAW_SOURCE_DIR)
  if(NOT DEFINED ${var} OR "${${var}}" STREQUAL "")
    message(FATAL_ERROR "Missing required CMake variable ${var}")
  endif()
endforeach()

find_package(OpenMP REQUIRED COMPONENTS CXX)

file(GLOB_RECURSE LIBRAW_SOURCES CONFIGURE_DEPENDS
  "${LIBRAW_SOURCE_DIR}/src/*.cpp")
list(FILTER LIBRAW_SOURCES EXCLUDE REGEX "/[^/]*_ph\\.cpp$")

add_library(rawprobe_libraw STATIC ${LIBRAW_SOURCES})
target_include_directories(rawprobe_libraw PUBLIC "${LIBRAW_SOURCE_DIR}")
target_compile_definitions(rawprobe_libraw PUBLIC LIBRAW_NODLL PRIVATE _USE_MATH_DEFINES)
target_compile_features(rawprobe_libraw PUBLIC cxx_std_11)
set_target_properties(rawprobe_libraw PROPERTIES CXX_EXTENSIONS ON)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(rawprobe_libraw PRIVATE -w)
endif()
if(WIN32)
  target_link_libraries(rawprobe_libraw PUBLIC ws2_32)
else()
  target_link_libraries(rawprobe_libraw PUBLIC m)
endif()

add_executable(rawspeed_probe
  src/probe_main.cpp
  src/arms.cpp
  src/adapter.cpp
  src/dng_scan.cpp)

target_include_directories(rawspeed_probe PRIVATE
  "${CMAKE_CURRENT_SOURCE_DIR}/src"
  "${RAWSPEED_SOURCE_DIR}/src/librawspeed"
  "${RAWSPEED_SOURCE_DIR}/src/external"
  "${RAWSPEED_BUILD_DIR}/src"
  "${LIBRAW_SOURCE_DIR}")

if(NOT DEFINED RAWSPEED_CAMERAS_XML OR "${RAWSPEED_CAMERAS_XML}" STREQUAL "")
  set(RAWSPEED_CAMERAS_XML "${RAWSPEED_SOURCE_DIR}/data/cameras.xml")
endif()
target_compile_definitions(rawspeed_probe PRIVATE
  RAWPROBE_DEFAULT_CAMERAS_XML="${RAWSPEED_CAMERAS_XML}")

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(rawspeed_probe PRIVATE -Wall -Wextra -Wpedantic)
endif()

target_link_libraries(rawspeed_probe PRIVATE
  "${RAWSPEED_LIBRARY}"
  "${PUGIXML_LIBRARY}"
  "${ZLIB_LIBRARY}"
  rawprobe_libraw
  OpenMP::OpenMP_CXX)
