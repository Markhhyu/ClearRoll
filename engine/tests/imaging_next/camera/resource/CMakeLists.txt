cmake_minimum_required(VERSION 3.25)
project(r49u LANGUAGES C CXX)
set(BUILD_TESTING OFF)
set(SPEKTRALAB_ENABLE_LTO OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_NATIVE_RAW OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_HOST OFF CACHE BOOL "")
get_filename_component(engine "${CMAKE_CURRENT_LIST_DIR}/../../../.." ABSOLUTE)
add_subdirectory("${engine}" engine EXCLUDE_FROM_ALL)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
add_custom_command(OUTPUT setup.inc film.inc
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/extract.py"
        "${engine}" "${CMAKE_CURRENT_BINARY_DIR}/setup.inc"
    DEPENDS extract.py "${engine}/src/pipeline/pipeline.cpp" "${engine}/src/core/digital_intermediate.cpp"
    VERBATIM)
add_executable(r49u resource.cpp setup.inc film.inc)
target_include_directories(r49u PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
target_link_libraries(r49u PRIVATE spektralab_core)
if(MINGW)
    target_link_options(r49u PRIVATE "-Wl,-Map,r49u.map")
endif()
enable_testing()
add_test(NAME resource_replay COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/study.py" replay)
