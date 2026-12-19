cmake_minimum_required(VERSION 3.22)
project(vulkan_study LANGUAGES C CXX)
find_path(STUDY_HEADERS vulkan/vulkan_core.h REQUIRED)
find_program(STUDY_GLSLANG NAMES glslangValidator glslang REQUIRED)

set(volk "${CMAKE_CURRENT_SOURCE_DIR}/../../engine/third_party/volk")
add_executable(vk_study study.cpp "${volk}/volk.c")
target_compile_features(vk_study PRIVATE cxx_std_23)
target_include_directories(vk_study PRIVATE "${volk}" "${STUDY_HEADERS}")
target_link_libraries(vk_study PRIVATE ${CMAKE_DL_LIBS})
foreach(mode IN ITEMS 0 1 2)
    set(shader "${CMAKE_CURRENT_BINARY_DIR}/pass${mode}.spv")
    add_custom_command(OUTPUT "${shader}"
        COMMAND "${STUDY_GLSLANG}" -V --target-env vulkan1.2 "-DMODE=${mode}"
                "${CMAKE_CURRENT_SOURCE_DIR}/roundtrip.comp" -o "${shader}"
        DEPENDS roundtrip.comp VERBATIM)
    target_sources(vk_study PRIVATE "${shader}")
endforeach()

enable_testing()
add_test(NAME vk_study_controls COMMAND vk_study --controls)
