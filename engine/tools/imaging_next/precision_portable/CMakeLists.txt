cmake_minimum_required(VERSION 3.22)
project(precision_portable LANGUAGES CXX)
find_package(Python3 3.12 REQUIRED COMPONENTS Interpreter)
find_package(Threads REQUIRED)

# Stage before compilation, into a new build directory. No dependency on the
# current product checkout, any prior experiment or an installed application.
set(inputs "${CMAKE_CURRENT_BINARY_DIR}/inputs")
execute_process(
  COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/prepare.py" "${inputs}"
  TIMEOUT 90 COMMAND_ERROR_IS_FATAL ANY)
file(GLOB common "${inputs}/core/*.cpp")
add_library(pinned_core OBJECT ${common})
target_compile_features(pinned_core PUBLIC cxx_std_20)
target_include_directories(pinned_core PUBLIC "${inputs}/core")
target_link_libraries(pinned_core PUBLIC Threads::Threads)
target_compile_options(pinned_core PUBLIC -msse4.2 -ffp-contract=off)

enable_testing()
foreach(arm fields precise)
  add_executable(${arm} "../../../tests/imaging_next/precision_portable/check.cpp")
  target_link_libraries(${arm} PRIVATE pinned_core)
  target_include_directories(${arm} PRIVATE "${inputs}/${arm}")
  add_test(NAME ${arm} COMMAND ${arm} ${arm} WORKING_DIRECTORY "${inputs}/resources")
  set_tests_properties(${arm} PROPERTIES TIMEOUT 30 RUN_SERIAL TRUE)
endforeach()
