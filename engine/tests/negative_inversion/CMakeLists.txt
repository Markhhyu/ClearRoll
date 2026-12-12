cmake_minimum_required(VERSION 3.20...3.31)
project(ClearRollNegativeProbe LANGUAGES C CXX)

# Standalone research build. Reuse the production core and shader targets.
enable_testing()
set(SPEKTRALAB_REQUIRE_VULKAN ON)
add_subdirectory(../.. engine EXCLUDE_FROM_ALL)
add_executable(negative_probe probe.cpp)
target_include_directories(negative_probe PRIVATE ../../src ..)
target_link_libraries(negative_probe PRIVATE spektralab_engine)
if(MINGW)
    target_link_options(negative_probe PRIVATE -municode)
endif()

if(SPEKTRALAB_BUILD_NATIVE_RAW)
    target_sources(negative_probe PRIVATE images.cpp)
    target_compile_definitions(negative_probe PRIVATE NEGATIVE_IMAGE_PAIRS)
    target_link_libraries(negative_probe PRIVATE spk_image_io)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
endif()

option(NEGATIVE_SCAN_ICC "Convert embedded RGB ICC profiles on PNG scan input" OFF)
if(NEGATIVE_SCAN_ICC)
    if(NOT SPEKTRALAB_BUILD_NATIVE_RAW)
        message(FATAL_ERROR "NEGATIVE_SCAN_ICC requires SPEKTRALAB_BUILD_NATIVE_RAW")
    endif()
    find_package(ZLIB 1.2.9 REQUIRED)
    find_path(NEGATIVE_LCMS_INCLUDE lcms2.h HINTS "${SPEKTRALAB_INPUT_CODEC_PREFIX}/include" REQUIRED)
    find_library(NEGATIVE_LCMS_LIBRARY NAMES lcms2 HINTS "${SPEKTRALAB_INPUT_CODEC_PREFIX}/lib" REQUIRED)
    target_include_directories(negative_probe PRIVATE "${NEGATIVE_LCMS_INCLUDE}")
    target_link_libraries(negative_probe PRIVATE "${NEGATIVE_LCMS_LIBRARY}" ZLIB::ZLIB)
    target_compile_definitions(negative_probe PRIVATE NEGATIVE_SCAN_ICC)
    set(scan_args --icc)
endif()

foreach(api IN ITEMS 1.0 1.2)
    add_test(NAME negative_roundtrip_${api}
        COMMAND negative_probe "${CMAKE_CURRENT_BINARY_DIR}/engine/resources" --synthetic)
    set_tests_properties(negative_roundtrip_${api} PROPERTIES TIMEOUT 60
        ENVIRONMENT "SPEKTRAFILM_VULKAN_API=${api};SPEKTRAFILM_VULKAN_PIPELINE_CACHE=off")
    if(SPEKTRALAB_BUILD_NATIVE_RAW)
        add_test(NAME negative_images_${api} COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/image_pairs.py"
            "$<TARGET_FILE:negative_probe>" "${CMAKE_CURRENT_BINARY_DIR}/engine/resources" ${scan_args})
        add_test(NAME negative_scan_tags_${api} COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/scan_tags.py"
            "$<TARGET_FILE:negative_probe>" "${CMAKE_CURRENT_BINARY_DIR}/engine/resources" ${scan_args})
        add_test(NAME negative_flat_field_${api} COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/flat_field.py"
            "$<TARGET_FILE:negative_probe>" "${CMAKE_CURRENT_BINARY_DIR}/engine/resources")
        add_test(NAME negative_chart_${api} COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/chart.py"
            "$<TARGET_FILE:negative_probe>" "${CMAKE_CURRENT_BINARY_DIR}/engine/resources")
        add_test(NAME negative_sampling_${api} COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/sampling.py"
            "$<TARGET_FILE:negative_probe>" "${CMAKE_CURRENT_BINARY_DIR}/engine/resources")
        add_test(NAME negative_offset_${api} COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/offset.py"
            "$<TARGET_FILE:negative_probe>" "${CMAKE_CURRENT_BINARY_DIR}/engine/resources")
        add_test(NAME negative_spatial_offset_${api} COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/spatial_offset.py"
            "$<TARGET_FILE:negative_probe>" "${CMAKE_CURRENT_BINARY_DIR}/engine/resources")
        add_test(NAME negative_dark_frame_${api} COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/dark_frame.py"
            "$<TARGET_FILE:negative_probe>" "${CMAKE_CURRENT_BINARY_DIR}/engine/resources")
        add_test(NAME negative_dual_light_${api} COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/dual_light.py"
            "$<TARGET_FILE:negative_probe>" "${CMAKE_CURRENT_BINARY_DIR}/engine/resources")
        set_tests_properties(negative_images_${api} negative_scan_tags_${api} negative_flat_field_${api}
            negative_chart_${api} negative_sampling_${api} negative_offset_${api}
            negative_spatial_offset_${api} negative_dark_frame_${api} negative_dual_light_${api}
            PROPERTIES TIMEOUT 90
            ENVIRONMENT "SPEKTRAFILM_VULKAN_API=${api};SPEKTRAFILM_VULKAN_PIPELINE_CACHE=off")
    endif()
endforeach()
