cmake_minimum_required(VERSION 3.22...3.31)
project(raw_phase LANGUAGES CXX)
if(CMAKE_SOURCE_DIR STREQUAL CMAKE_BINARY_DIR)
    message(FATAL_ERROR "Use an isolated external build directory")
endif()
get_filename_component(engine "../../.." ABSOLUTE)
find_package(Python3 3.13 REQUIRED COMPONENTS Interpreter)
include("${engine}/cmake/LibRaw.cmake")
if(NOT SPEKTRALAB_LIBRAW_OPENMP)
    message(FATAL_ERROR "This experiment pins OpenMP on with a single worker")
endif()
add_custom_target(raw_phase_pins
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/pins.py" "${SPEKTRALAB_LIBRAW_SOURCE}"
    VERBATIM)
add_dependencies(spk_libraw raw_phase_pins)
# probe.cpp compiles the unchanged raw_decoder.cpp once to use its internal configure_compatible.
add_executable(raw_phase probe.cpp "${engine}/src/io/raw_headroom.cpp")
add_dependencies(raw_phase raw_phase_pins)
target_include_directories(raw_phase PRIVATE "${engine}/src/io")
target_link_libraries(raw_phase PRIVATE spk_libraw)
target_compile_features(raw_phase PRIVATE cxx_std_20)

enable_testing()
add_test(NAME raw_phase_offline COMMAND "${Python3_EXECUTABLE}" -B -m unittest discover
    -s "${engine}/tests/imaging_next/raw_phase" -v)
add_test(NAME raw_phase_native COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/capture.py" --probe "$<TARGET_FILE:raw_phase>"
    --out "${CMAKE_CURRENT_BINARY_DIR}/evidence"
    --reference "${engine}/tests/imaging_next/raw_phase/observations.jsonl")
set_tests_properties(raw_phase_offline PROPERTIES TIMEOUT 45 FAIL_REGULAR_EXPRESSION "Ran 0 tests")
set_tests_properties(raw_phase_native PROPERTIES TIMEOUT 210)
