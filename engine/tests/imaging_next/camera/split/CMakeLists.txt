cmake_minimum_required(VERSION 3.25)
project(r49w LANGUAGES C CXX)
set(BUILD_TESTING OFF)
set(SPEKTRALAB_ENABLE_LTO OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_NATIVE_RAW OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_HOST OFF CACHE BOOL "")
get_filename_component(engine "${CMAKE_CURRENT_LIST_DIR}/../../../.." ABSOLUTE)
add_subdirectory("${engine}" engine EXCLUDE_FROM_ALL)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
add_custom_command(OUTPUT setup.inc film.inc basis.inc harness.inc
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/prepare.py"
        "${engine}" "${CMAKE_CURRENT_BINARY_DIR}/setup.inc"
    DEPENDS prepare.py ../resource/extract.py ../resource/resource.cpp
        "${engine}/src/core/camera_ssf.cpp" "${engine}/src/pipeline/pipeline.cpp"
        "${engine}/src/core/digital_intermediate.cpp"
    VERBATIM)
add_executable(r49w probe.cpp setup.inc film.inc basis.inc harness.inc)
target_include_directories(r49w PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
target_link_libraries(r49w PRIVATE spektralab_core)
if(MINGW)
    target_link_options(r49w PRIVATE "-Wl,-Map,r49w.map")
endif()
enable_testing()
add_test(NAME split_replay COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/study.py" replay)
