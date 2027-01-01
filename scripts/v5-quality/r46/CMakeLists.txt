cmake_minimum_required(VERSION 3.25)
project(r46 LANGUAGES C CXX)
set(BUILD_TESTING OFF)
set(SPEKTRALAB_ENABLE_LTO OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_NATIVE_RAW OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_DESKTOP OFF CACHE BOOL "")
set(SPEKTRALAB_REQUIRE_VULKAN ON CACHE BOOL "")
get_filename_component(engine "${CMAKE_CURRENT_LIST_DIR}/../../../engine" ABSOLUTE)
add_subdirectory("${engine}" engine EXCLUDE_FROM_ALL)
if(NOT TARGET spektralab_engine)
    message(FATAL_ERROR "Vulkan headers and glslang are required")
endif()
find_package(Python3 REQUIRED COMPONENTS Interpreter)
set(proxy "${engine}/tests/imaging_next/controls/filter_units/filter_forward.py")
set(header "${engine}/src/gpu/gpu.hpp")
add_custom_command(OUTPUT forward.inc
    COMMAND "${CMAKE_COMMAND}" -E rm -f forward.inc
    COMMAND "${Python3_EXECUTABLE}" -B "${proxy}" "${header}" forward.inc
    DEPENDS "${proxy}" "${header}" VERBATIM)
add_executable(r46 probe.cpp forward.inc)
target_compile_definitions(r46 PRIVATE SPK_VULKAN_BACKEND=1)
target_include_directories(r46 PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
target_include_directories(r46 PRIVATE "${engine}/src" "${engine}/include" "${engine}/src/core")
target_link_libraries(r46 PRIVATE spektralab_engine)

option(R46_PATHS "Build additional print route controls" OFF)
if(R46_PATHS)
    # Native r46 links the unmodified static library. In the route target only,
    # supply the pipeline translation unit before that archive is searched.
    set(original "${engine}/src/pipeline/pipeline.cpp")
    add_custom_command(OUTPUT r46_switch.cpp
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/switches.py"
                "${original}" r46_switch.cpp
        DEPENDS switches.py "${original}" VERBATIM)
    add_executable(route probe.cpp r46_switch.cpp)
    add_dependencies(route r46)
    target_compile_definitions(r46 PRIVATE R46_PATHS=1)
    target_compile_definitions(route PRIVATE SPK_VULKAN_BACKEND=1 R46_PATHS=1 R46_SWITCHES=1)
    target_include_directories(route PRIVATE "${CMAKE_CURRENT_BINARY_DIR}" "${engine}/src/pipeline"
                               "${engine}/src" "${engine}/include" "${engine}/src/core")
    target_link_libraries(route PRIVATE spektralab_engine)
endif()
