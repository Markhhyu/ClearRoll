cmake_minimum_required(VERSION 3.25)
project(r49 LANGUAGES C CXX)
set(BUILD_TESTING OFF)
set(SPEKTRALAB_ENABLE_LTO OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_NATIVE_RAW OFF CACHE BOOL "")
set(SPEKTRALAB_BUILD_HOST OFF CACHE BOOL "")
get_filename_component(engine "${CMAKE_CURRENT_LIST_DIR}/../../../.." ABSOLUTE)
add_subdirectory("${engine}" engine EXCLUDE_FROM_ALL)
add_executable(r49 identity.cpp)
target_link_libraries(r49 PRIVATE spektralab_core)
if(MINGW)
    target_link_options(r49 PRIVATE "-Wl,-Map,r49.map")
endif()

# Only offline tests. Never launch a new instrumented batch from CTest.
enable_testing()
find_package(Python3 REQUIRED COMPONENTS Interpreter)
add_test(NAME r49_controls COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/controls.py")
add_test(NAME r49_archive COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/study.py" "${CMAKE_CURRENT_SOURCE_DIR}/evidence.json")
