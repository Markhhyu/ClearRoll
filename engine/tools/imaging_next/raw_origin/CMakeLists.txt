cmake_minimum_required(VERSION 3.22...3.31)
project(raw_origin LANGUAGES CXX)
get_filename_component(engine "../../.." ABSOLUTE)
get_filename_component(repo "${engine}/.." ABSOLUTE)
cmake_path(IS_PREFIX repo "${CMAKE_BINARY_DIR}" NORMALIZE inside_repo)
if(inside_repo)
    message(FATAL_ERROR "Use an external build directory")
endif()
find_package(Python3 3.13 REQUIRED COMPONENTS Interpreter)
enable_testing()
set(here "${CMAKE_CURRENT_SOURCE_DIR}")
set(out "${CMAKE_CURRENT_BINARY_DIR}")
option(RAW_ORIGIN_INCLUDE_PHASE_TESTS "Run both independent controls on a fresh CI runner" OFF)
if(RAW_ORIGIN_INCLUDE_PHASE_TESTS)
    add_subdirectory(../raw_phase phase)
else()
    include("${engine}/cmake/LibRaw.cmake")
    if(NOT SPEKTRALAB_LIBRAW_OPENMP)
        message(FATAL_ERROR "This experiment pins OpenMP on with a single worker")
    endif()
    add_custom_target(raw_phase_pins
        COMMAND "${Python3_EXECUTABLE}" -B "${here}/../raw_phase/pins.py" "${SPEKTRALAB_LIBRAW_SOURCE}"
        VERBATIM)
    add_dependencies(spk_libraw raw_phase_pins)
endif()

set(sha "${engine}/../scripts/raw-study/rawspeed/src")
set(tests "${engine}/tests/imaging_next/raw_origin")
add_custom_command(
    OUTPUT "${out}/decoder.inc" "${out}/observer.inc" "${out}/allow.inc"
    COMMAND "${Python3_EXECUTABLE}" -B "${here}/generate.py" "${out}"
    DEPENDS generate.py ../raw_phase/probe.cpp "${engine}/src/io/raw_decoder.cpp"
            "${sha}/sha256.hpp" "${tests}/../raw_phase/observations.jsonl"
    VERBATIM)
add_executable(raw_origin probe.cpp "${engine}/src/io/raw_headroom.cpp"
    "${out}/decoder.inc" "${out}/observer.inc" "${out}/allow.inc")
add_dependencies(raw_origin raw_phase_pins)
target_compile_features(raw_origin PRIVATE cxx_std_20)
target_include_directories(raw_origin PRIVATE "${engine}/src/io" "${out}" "${sha}")
target_link_libraries(raw_origin PRIVATE spk_libraw)

add_test(NAME raw_origin_offline COMMAND "${Python3_EXECUTABLE}" -B -m unittest discover -s "${tests}" -v)
add_test(NAME raw_origin_native COMMAND "${Python3_EXECUTABLE}" -B "${here}/run_origin.py"
    --probe "$<TARGET_FILE:raw_origin>" --out "${out}/origin-evidence"
    --reference "${tests}/observations.jsonl")
set_tests_properties(raw_origin_offline PROPERTIES TIMEOUT 45 FAIL_REGULAR_EXPRESSION "Ran 0 tests")
set_tests_properties(raw_origin_native PROPERTIES TIMEOUT 210 RUN_SERIAL TRUE)
