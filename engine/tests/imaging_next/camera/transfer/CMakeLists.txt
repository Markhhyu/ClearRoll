cmake_minimum_required(VERSION 3.25)
project(r49t LANGUAGES C CXX)
set(BUILD_TESTING OFF)
set(SPEKTRALAB_ENABLE_LTO OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_NATIVE_RAW OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_HOST OFF CACHE BOOL "")
get_filename_component(engine "${CMAKE_CURRENT_LIST_DIR}/../../../.." ABSOLUTE)
add_subdirectory("${engine}" engine EXCLUDE_FROM_ALL)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
add_custom_command(OUTPUT original.inc
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/extract.py" original.inc
    DEPENDS extract.py ../r49/identity.cpp "${engine}/host/session_handlers.cpp"
            "${engine}/host/export_handlers.cpp" "${engine}/src/pipeline/pipeline.cpp"
    VERBATIM)
find_path(HEADERS_RAW libraw/libraw.h REQUIRED)
add_executable(r49t transfer.cpp original.inc)
target_include_directories(r49t PRIVATE "${CMAKE_CURRENT_BINARY_DIR}"
    "${engine}" "${engine}/include" "${engine}/src" "${engine}/host"
    "${HEADERS_RAW}" "${engine}/third_party/onnxruntime/include")
target_link_libraries(r49t PRIVATE spektralab_core)
if(MINGW)
    target_link_options(r49t PRIVATE "-Wl,-Map,r49t.map")
endif()
enable_testing()
foreach(test IN ITEMS controls replay)
    add_test(NAME "transfer_${test}" COMMAND "${Python3_EXECUTABLE}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/study.py" "${test}")
endforeach()
