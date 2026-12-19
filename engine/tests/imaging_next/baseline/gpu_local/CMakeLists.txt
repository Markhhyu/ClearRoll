cmake_minimum_required(VERSION 3.22)
project(subject_gpu LANGUAGES C CXX)
set(STUDY_STANDARD 20)
get_filename_component(root "${CMAKE_CURRENT_SOURCE_DIR}/../../../../.." ABSOLUTE)
add_subdirectory("${root}/scripts/imaging-next" study EXCLUDE_FROM_ALL)
set(h "${root}/engine/host")
add_executable(subject_gpu probe.cpp
    ${h}/local_adjust.cpp ${h}/subject_mask.cpp ${h}/segmentation_model.cpp
    ${h}/ai/ort_session.cpp ${h}/ai/inpaint_fast_ort.cpp
    ${h}/ai/inpaint_worker_proc.cpp ${h}/ai/inpaint_worker_client.cpp ${h}/ai/ai_runtime.cpp)
target_compile_features(subject_gpu PRIVATE cxx_std_20)
target_include_directories(subject_gpu PRIVATE ${h} ${root}/engine/src ${root}/engine/src/core
    ${root}/engine/include ${root}/engine/third_party/onnxruntime/include)
target_link_libraries(subject_gpu PRIVATE spektralab_engine ${CMAKE_DL_LIBS})
