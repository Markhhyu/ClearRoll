cmake_minimum_required(VERSION 3.22)
project(ClearRollCompilerStudy LANGUAGES C CXX)

# Standalone entry point. Never change the production project's C++20 default.
if(NOT CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$" OR MSVC
   OR NOT CMAKE_SYSTEM_PROCESSOR MATCHES "^(AMD64|x86_64|amd64)$")
    message(FATAL_ERROR "The study compares x86-64 GCC and Clang (GNU driver)")
endif()
if(NOT STUDY_STANDARD MATCHES "^(20|23)$" OR NOT CMAKE_BUILD_TYPE STREQUAL "Release")
    message(FATAL_ERROR "Specify STUDY_STANDARD=20 or 23 and CMAKE_BUILD_TYPE=Release")
endif()

include(CTest)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
set(SPEKTRALAB_ENABLE_LTO OFF)
set(SPEKTRALAB_ENABLE_AVX2 OFF)
set(SPEKTRALAB_BUILD_NATIVE_RAW OFF)
set(SPEKTRALAB_REQUIRE_VULKAN ON)
set(SPEKTRALAB_BUILD_TEST_DLL ON)
add_compile_options(-msse4.2 -ffp-contract=off)
get_filename_component(engine "${CMAKE_CURRENT_SOURCE_DIR}/../../engine" ABSOLUTE)
add_subdirectory("${engine}" engine EXCLUDE_FROM_ALL)

add_executable(study_stages "${engine}/tests/imaging_next/baseline/stages.cpp")
target_compile_definitions(study_stages PRIVATE SPK_VULKAN_BACKEND=1)
target_include_directories(study_stages PRIVATE "${engine}/include" "${engine}/src")
target_link_libraries(study_stages PRIVATE spektralab_engine)
# The engine sets a directory-local standard. Set the actual targets, not just
# the parent cache entry, and check compile_commands.json before measuring.
get_property(targets DIRECTORY "${engine}" PROPERTY BUILDSYSTEM_TARGETS)
foreach(target IN LISTS targets ITEMS study_stages)
    set_target_properties(${target} PROPERTIES
        CXX_STANDARD ${STUDY_STANDARD} CXX_STANDARD_REQUIRED ON CXX_EXTENSIONS ON)
endforeach()

add_custom_target(study DEPENDS study_stages spektralab_engine_shared
    spk_dump_json spk_dump_setup spk_diffusion_psf spk_phase2_core spk_phase3_core
    spk_vulkan_smoke spk_vulkan_fused_parity spk_vulkan_optical_dodge_burn)
