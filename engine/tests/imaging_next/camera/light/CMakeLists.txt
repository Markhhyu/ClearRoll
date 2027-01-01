cmake_minimum_required(VERSION 3.25)
project(r49x LANGUAGES C CXX)
set(BUILD_TESTING OFF)
set(SPEKTRALAB_ENABLE_LTO OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_NATIVE_RAW OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_HOST OFF CACHE BOOL "")
get_filename_component(engine "${CMAKE_CURRENT_LIST_DIR}/../../../.." ABSOLUTE)
add_subdirectory("${engine}" engine EXCLUDE_FROM_ALL)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
add_custom_command(OUTPUT setup.inc film.inc harness.inc
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/prepare.py"
        "${engine}" "${CMAKE_CURRENT_BINARY_DIR}/setup.inc"
    DEPENDS prepare.py ../resource/extract.py ../resource/resource.cpp
        "${engine}/src/core/hanatos.cpp" "${engine}/src/pipeline/pipeline.cpp"
        "${engine}/src/core/digital_intermediate.cpp"
    VERBATIM)
add_executable(r49x probe.cpp setup.inc film.inc harness.inc)
target_include_directories(r49x PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
target_link_libraries(r49x PRIVATE spektralab_core)
if(MINGW)
    target_link_options(r49x PRIVATE "-Wl,-Map,r49x.map")
endif()
enable_testing()
add_test(NAME light_replay COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/study.py" replay)
add_test(NAME light_white_replay COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/white.py" replay)
