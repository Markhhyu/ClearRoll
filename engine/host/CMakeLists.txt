# clearroll-host: the engine as a child process (desktop/HOST-PROTOCOL.md).
include("${CMAKE_CURRENT_SOURCE_DIR}/../cmake/Codecs.cmake")
include("${CMAKE_CURRENT_SOURCE_DIR}/../cmake/InputCodecs.cmake")
include("${CMAKE_CURRENT_SOURCE_DIR}/../cmake/JpegXL.cmake")
include("${CMAKE_CURRENT_SOURCE_DIR}/../cmake/LensCorrection.cmake")
add_library(spk_host_ai STATIC
    ai/ort_session.cpp
    ai/inpaint_fast_ort.cpp
    ai/inpaint_worker_proc.cpp
    ai/inpaint_worker_client.cpp
    ai/ai_runtime.cpp
)
target_compile_features(spk_host_ai PUBLIC cxx_std_20)
if(CMAKE_DL_LIBS)
    target_link_libraries(spk_host_ai PRIVATE ${CMAKE_DL_LIBS})
endif()
target_include_directories(spk_host_ai PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${CMAKE_CURRENT_SOURCE_DIR}/../include"
    "${CMAKE_CURRENT_SOURCE_DIR}/../src"
    "${CMAKE_CURRENT_SOURCE_DIR}/../src/core"
    "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/onnxruntime/include")

add_library(spk_export_digest STATIC export_digest.cpp)
target_compile_features(spk_export_digest PRIVATE cxx_std_20)
if(WIN32)
    target_link_libraries(spk_export_digest PRIVATE bcrypt)
else()
    find_package(OpenSSL REQUIRED COMPONENTS Crypto)
    target_link_libraries(spk_export_digest PRIVATE OpenSSL::Crypto)
endif()

add_executable(clearroll-host
    main.cpp
    ai_handlers.cpp
    camera_profile.cpp
    color_calibration.cpp
    decode_wire.cpp
    dng_opcodes.cpp
    export_handlers.cpp
    local_grade.cpp
    host_context.cpp
    mask_handlers.cpp
    retouch_handlers.cpp
    rpc_router.cpp
    rpc_transport.cpp
    session_handlers.cpp
    view_request.cpp
    pair_source.cpp
    image_io.cpp
    instant_caption.cpp
    instant_finish.cpp
    input_formats.cpp
    lens_correction.cpp
    lens_db.cpp
    local_adjust.cpp
    optical_dodge_burn.cpp
    retouch_pipeline.cpp
    subject_mask.cpp
    segmentation_model.cpp
    shm_ring.cpp
    output.cpp
    output_codecs.cpp
    platform.cpp
    stb_impl.cpp
    tiff_ifd.cpp
    white_balance.cpp
    watermark.cpp
    stb_truetype_impl.cpp
)
target_compile_features(clearroll-host PRIVATE cxx_std_20)
target_include_directories(clearroll-host PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${CMAKE_CURRENT_SOURCE_DIR}/../include"
    "${CMAKE_CURRENT_SOURCE_DIR}/../src"
    "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/onnxruntime/include"
    "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/stb")
target_link_libraries(clearroll-host PRIVATE spk_export_digest spk_host_ai spk_image_io spk_libraw spektralab_engine spektralab_core spk_codec_jpeg spk_codec_png spk_codec_webpmux spk_codec_avif spk_codec_jxl spk_input_codecs spk_lens)

set(SPEKTRALAB_LAYER2_SPIKE_COMPILER "" CACHE FILEPATH "Opt-in slangc executable for the WP-2C host probe")
if(SPEKTRALAB_LAYER2_SPIKE_COMPILER)
    if(NOT BUILD_TESTING)
        message(FATAL_ERROR "The Layer 2 probe requires BUILD_TESTING")
    endif()
    execute_process(COMMAND "${SPEKTRALAB_LAYER2_SPIKE_COMPILER}" -version
        RESULT_VARIABLE layer2_compiler_result OUTPUT_VARIABLE layer2_compiler_version
        ERROR_VARIABLE layer2_compiler_version OUTPUT_STRIP_TRAILING_WHITESPACE
        ERROR_STRIP_TRAILING_WHITESPACE)
    if(NOT layer2_compiler_result STREQUAL "0" OR NOT layer2_compiler_version STREQUAL "2026.23.1")
        message(FATAL_ERROR "The Layer 2 probe requires slangc 2026.23.1; found '${layer2_compiler_version}'")
    endif()
    set(layer2_dir "${CMAKE_CURRENT_BINARY_DIR}/layer2-spike")
    # Slang's direct SPIR-V emitter warns about targeting SPIR-V 1.0.
    # Generate GLSL from the same source and use the engine's Vulkan 1.0 compiler.
    function(spk_layer2_probe_shader kernel source wgsl_name)
        set(source "${CMAKE_CURRENT_SOURCE_DIR}/../src/shaders/shared/${source}")
        set(spirv "${layer2_dir}/vulkan/${kernel}.spv")
        set(legacy_spirv "${layer2_dir}/vulkan-1.0/${kernel}.spv")
        set(glsl "${layer2_dir}/${kernel}.comp")
        set(wgsl "${layer2_dir}/${wgsl_name}.wgsl")
        add_custom_command(OUTPUT "${spirv}" "${legacy_spirv}" "${wgsl}"
            BYPRODUCTS "${glsl}"
            COMMAND "${CMAKE_COMMAND}" -E make_directory "${layer2_dir}/vulkan" "${layer2_dir}/vulkan-1.0"
            COMMAND "${SPEKTRALAB_LAYER2_SPIKE_COMPILER}" "${source}" ${ARGN} -entry main
                -target spirv -profile spirv_1_5 -o "${spirv}"
            COMMAND "${SPEKTRALAB_LAYER2_SPIKE_COMPILER}" "${source}" ${ARGN} -entry main
                -target glsl -o "${glsl}"
            COMMAND "${SPEKTRALAB_GLSLANG}" -V --target-env vulkan1.0 -o "${legacy_spirv}" "${glsl}"
            COMMAND "${SPEKTRALAB_LAYER2_SPIKE_COMPILER}" "${source}" ${ARGN} -entry main
                -target wgsl -o "${wgsl}"
            DEPENDS "${source}" "${SPEKTRALAB_LAYER2_SPIKE_COMPILER}" "${SPEKTRALAB_GLSLANG}" VERBATIM)
        set(layer2_probe_outputs ${layer2_probe_outputs} "${spirv}" "${legacy_spirv}" "${wgsl}" PARENT_SCOPE)
    endfunction()
    spk_layer2_probe_shader(spk_layer2_spike layer2.slang layer2)
    spk_layer2_probe_shader(spk_view_grade_linear layer2_linear.slang spk_view_grade_linear)
    spk_layer2_probe_shader(spk_view_local_linear layer2_linear.slang spk_view_local_linear -DSPK_LAYER2_LOCAL=1)
    # Local clarity: the probe builds the same blurred luma plane the renderer
    # does, from the same source.
    spk_layer2_probe_shader(spk_clarity_grid layer2_linear.slang spk_clarity_grid -DSPK_LAYER2_CLARITY=1)
    # The normal Vulkan loader runs these two precision probes at startup.
    add_custom_target(spk_layer2_spike_shaders
        COMMAND "${CMAKE_COMMAND}" -E copy_if_different
            "${vulkan_shader_dir}/spk_math_probe.spv" "${vulkan_shader_dir}/spk_split_probe.spv" "${layer2_dir}/vulkan"
        COMMAND "${CMAKE_COMMAND}" -E copy_if_different
            "${vulkan_shader_dir}/spk_math_probe.spv" "${vulkan_shader_dir}/spk_split_probe.spv" "${layer2_dir}/vulkan-1.0"
        DEPENDS ${layer2_probe_outputs} VERBATIM)
    add_dependencies(spk_layer2_spike_shaders spektralab_vulkan_resources)
    add_dependencies(clearroll-host spk_layer2_spike_shaders)
    target_sources(clearroll-host PRIVATE ../tests/layer2_spike.cpp ../tests/layer2_linear_probe.cpp)
    target_compile_definitions(clearroll-host PRIVATE SPK_LAYER2_SPIKE)
    target_compile_definitions(spektralab_engine PRIVATE SPK_LAYER2_SPIKE)
endif()

if(DEFINED CLEARROLL_HOST_VERSION)
    target_compile_definitions(clearroll-host PRIVATE CLEARROLL_HOST_VERSION="${CLEARROLL_HOST_VERSION}")
elseif(DEFINED SPEKTRALAB_HOST_VERSION)
    target_compile_definitions(clearroll-host PRIVATE CLEARROLL_HOST_VERSION="${SPEKTRALAB_HOST_VERSION}")
endif()

if(BUILD_TESTING)
    find_package(Python3 QUIET COMPONENTS Interpreter)
    if(Python3_Interpreter_FOUND)
        foreach(workflow source bayer_rcd navigation proof cineon film_edge pair no_film no_film_upstream exposure_hold rejected_edit print_geometry overscan_grid cube_delivery retouch_cache vk_cache process_version pv2 linear_print view_tier_cache mask_preview view_resample)
            add_test(NAME spk_host_${workflow}_workflow COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/../tests/host_${workflow}.py"
                --host "$<TARGET_FILE:clearroll-host>" --resources "${CMAKE_CURRENT_BINARY_DIR}/../resources")
            set_tests_properties(spk_host_${workflow}_workflow PROPERTIES TIMEOUT 180 RESOURCE_LOCK spektralab_gpu
                ENVIRONMENT "PYTHONIOENCODING=utf-8")
        endforeach()
        add_test(NAME spk_host_tiff_input_profile_workflow COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/../tests/host_tiff_input_profile.py"
            --host "$<TARGET_FILE:clearroll-host>" --resources "${CMAKE_CURRENT_BINARY_DIR}/../resources")
        set_tests_properties(spk_host_tiff_input_profile_workflow PROPERTIES TIMEOUT 180 RESOURCE_LOCK spektralab_gpu
            ENVIRONMENT "PYTHONIOENCODING=utf-8")
    endif()
    add_executable(spk_host_lens ../tests/host_lens.cpp lens_correction.cpp lens_db.cpp platform.cpp)
    target_compile_features(spk_host_lens PRIVATE cxx_std_20)
    target_include_directories(spk_host_lens PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}/../src")
    target_link_libraries(spk_host_lens PRIVATE spk_lens)
    if(WIN32)
        target_link_libraries(spk_host_lens PRIVATE shell32)
    endif()
    if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
        target_link_options(spk_host_lens PRIVATE -static)
    endif()
    add_test(NAME spk_host_lens COMMAND spk_host_lens "${CMAKE_CURRENT_BINARY_DIR}/lens-tests")
    # WP-3I: the DNG opcode subset (WarpRectilinear / FixVignetteRadial), the
    # .dcp HueSatMap/LookTable reader, and manual lens selection with its
    # independent sub-switches. All fixtures are synthesized here, so the test
    # needs no camera samples.
    add_executable(spk_host_dng_opcodes ../tests/host_dng_opcodes.cpp
        camera_profile.cpp color_calibration.cpp decode_wire.cpp dng_opcodes.cpp lens_correction.cpp
        lens_db.cpp platform.cpp white_balance.cpp ../src/core/json.cpp)
    target_compile_features(spk_host_dng_opcodes PRIVATE cxx_std_20)
    target_include_directories(spk_host_dng_opcodes PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/../src" "${CMAKE_CURRENT_SOURCE_DIR}/../src/core")
    # color_calibration.cpp consumes the engine's DNG maths (spk_image_io) and
    # white_balance.cpp opens LibRaw for its multiplier helpers.
    target_link_libraries(spk_host_dng_opcodes PRIVATE spk_lens spk_image_io spk_libraw)
    if(WIN32)
        target_link_libraries(spk_host_dng_opcodes PRIVATE shell32)
    endif()
    if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
        target_link_options(spk_host_dng_opcodes PRIVATE -static)
    endif()
    add_test(NAME spk_host_dng_opcodes COMMAND spk_host_dng_opcodes "${CMAKE_CURRENT_BINARY_DIR}/dng-opcode-tests")
    # The instant-print card is header-only so its geometry and pixel copy can
    # be exercised without the engine, LibRaw, Vulkan or ONNX.
    add_executable(spk_host_instant_frame ../tests/host_instant_frame.cpp)
    target_compile_features(spk_host_instant_frame PRIVATE cxx_std_20)
    target_include_directories(spk_host_instant_frame PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
    add_test(NAME spk_host_instant_frame COMMAND spk_host_instant_frame)
    add_executable(spk_host_cancel_queue ../tests/host_cancel_queue.cpp)
    target_compile_features(spk_host_cancel_queue PRIVATE cxx_std_20)
    target_include_directories(spk_host_cancel_queue PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
    add_test(NAME spk_host_cancel_queue COMMAND spk_host_cancel_queue)
    add_executable(spk_host_instant_mtf ../tests/host_instant_mtf.cpp)
    target_compile_features(spk_host_instant_mtf PRIVATE cxx_std_20)
    target_include_directories(spk_host_instant_mtf PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
    add_test(NAME spk_host_instant_mtf COMMAND spk_host_instant_mtf)
    add_executable(spk_host_instant_caption ../tests/host_instant_caption.cpp instant_caption.cpp stb_truetype_impl.cpp)
    target_compile_features(spk_host_instant_caption PRIVATE cxx_std_20)
    target_include_directories(spk_host_instant_caption PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/stb")
    add_test(NAME spk_host_instant_caption COMMAND spk_host_instant_caption
        "${CMAKE_CURRENT_SOURCE_DIR}/../resources_product/fonts/PatrickHand-Regular.ttf"
        "${CMAKE_CURRENT_SOURCE_DIR}/../resources_product/fonts/MaShanZheng-Regular.ttf")
    add_executable(spk_host_watermark ../tests/host_watermark.cpp watermark.cpp stb_truetype_impl.cpp)
    target_compile_features(spk_host_watermark PRIVATE cxx_std_20)
    target_include_directories(spk_host_watermark PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/stb")
    add_test(NAME spk_host_watermark COMMAND spk_host_watermark
        "${CMAKE_CURRENT_SOURCE_DIR}/../resources_product/fonts/LiberationSans-Bold.ttf")
    add_executable(spk_host_instant_finish ../tests/host_instant_finish.cpp instant_finish.cpp)
    target_compile_features(spk_host_instant_finish PRIVATE cxx_std_20)
    target_include_directories(spk_host_instant_finish PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
    add_test(NAME spk_host_instant_finish COMMAND spk_host_instant_finish)
    add_executable(spk_host_export_pipeline ../tests/host_export_pipeline.cpp platform.cpp)
    target_compile_features(spk_host_export_pipeline PRIVATE cxx_std_20)
    target_link_libraries(spk_host_export_pipeline PRIVATE spk_export_digest)
    target_include_directories(spk_host_export_pipeline PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
    if(WIN32)
        target_link_libraries(spk_host_export_pipeline PRIVATE shell32)
    endif()
    if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
        target_link_options(spk_host_export_pipeline PRIVATE -static)
    endif()
    add_test(NAME spk_host_export_pipeline COMMAND spk_host_export_pipeline "${CMAKE_CURRENT_BINARY_DIR}/export-pipeline-tests")
    add_executable(spk_host_inputs ../tests/host_inputs.cpp image_io.cpp input_formats.cpp lens_correction.cpp lens_db.cpp platform.cpp
        camera_profile.cpp color_calibration.cpp dng_opcodes.cpp stb_impl.cpp tiff_ifd.cpp white_balance.cpp)
    target_compile_features(spk_host_inputs PRIVATE cxx_std_20)
    target_include_directories(spk_host_inputs PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}/../src"
        "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/stb")
    target_link_libraries(spk_host_inputs PRIVATE spk_image_io spk_libraw spk_codec_jpeg spk_input_codecs spk_lens)
    if(WIN32)
        target_link_libraries(spk_host_inputs PRIVATE shell32)
    endif()
    if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
        target_link_options(spk_host_inputs PRIVATE -static)
    endif()
    add_test(NAME spk_host_inputs COMMAND spk_host_inputs "${CMAKE_CURRENT_BINARY_DIR}/input-tests"
        "${SPEKTRALAB_INPUT_CODEC_PREFIX}/share/spektralab-input-codecs/tests/with-alpha-512x512.heic")
    add_executable(spk_host_neutral ../tests/host_neutral.cpp white_balance.cpp)
    target_compile_features(spk_host_neutral PRIVATE cxx_std_20)
    target_include_directories(spk_host_neutral PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}/../src")
    target_link_libraries(spk_host_neutral PRIVATE spk_libraw)
    if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
        target_link_options(spk_host_neutral PRIVATE -static)
    endif()
    add_test(NAME spk_host_neutral COMMAND spk_host_neutral)
    # local_adjust.cpp and subject_mask.cpp have no engine or Vulkan dependency:
    # the test is the masked grade and its matte, with core/json.cpp for the wire.
    add_executable(spk_host_local_adjust ../tests/host_local_adjust.cpp
        local_adjust.cpp subject_mask.cpp segmentation_model.cpp ../src/core/json.cpp)
    target_compile_features(spk_host_local_adjust PRIVATE cxx_std_20)
    target_link_libraries(spk_host_local_adjust PRIVATE spk_host_ai)
    target_include_directories(spk_host_local_adjust PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/../include"
        "${CMAKE_CURRENT_SOURCE_DIR}/../src"
        "${CMAKE_CURRENT_SOURCE_DIR}/../src/core"
        "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/onnxruntime/include")
    if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
        target_link_options(spk_host_local_adjust PRIVATE -static)
    endif()
    add_test(NAME spk_host_local_adjust COMMAND spk_host_local_adjust)

    # WP-3E: the print-side optical dodge/burn map (parse, coverage raster,
    # per-tier cache). Same dependency set as spk_host_local_adjust -- no
    # engine, Vulkan or ONNX needed; the engine setter is exercised by
    # spk_vulkan_optical_dodge_burn and the real-host workflow.
    add_executable(spk_host_optical_dodge_burn ../tests/host_optical_dodge_burn.cpp
        local_adjust.cpp subject_mask.cpp segmentation_model.cpp optical_dodge_burn.cpp ../src/core/json.cpp)
    target_compile_features(spk_host_optical_dodge_burn PRIVATE cxx_std_20)
    target_link_libraries(spk_host_optical_dodge_burn PRIVATE spk_host_ai)
    target_include_directories(spk_host_optical_dodge_burn PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/../include"
        "${CMAKE_CURRENT_SOURCE_DIR}/../src"
        "${CMAKE_CURRENT_SOURCE_DIR}/../src/core"
        "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/onnxruntime/include")
    if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
        target_link_options(spk_host_optical_dodge_burn PRIVATE -static)
    endif()
    add_test(NAME spk_host_optical_dodge_burn COMMAND spk_host_optical_dodge_burn)

    # WP-3C: the PV2 local grade (opacity, luma/colour windows, monochrome)
    # dispatched on Vulkan against the host's CPU reference. Lives here because
    # it needs both the engine and the host's AI-linked local_adjust.cpp.
    add_executable(spk_local_grade_parity ../tests/local_grade_parity.cpp
        local_adjust.cpp subject_mask.cpp segmentation_model.cpp ../src/core/json.cpp)
    target_compile_features(spk_local_grade_parity PRIVATE cxx_std_20)
    target_include_directories(spk_local_grade_parity PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/../include"
        "${CMAKE_CURRENT_SOURCE_DIR}/../src"
        "${CMAKE_CURRENT_SOURCE_DIR}/../src/core"
        "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/onnxruntime/include")
    target_link_libraries(spk_local_grade_parity PRIVATE spk_host_ai spektralab_engine)
    add_dependencies(spk_local_grade_parity spektralab_vulkan_resources)
    if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
        target_link_options(spk_local_grade_parity PRIVATE -static)
    endif()
    add_test(NAME spk_local_grade_parity COMMAND spk_local_grade_parity
        "${CMAKE_CURRENT_BINARY_DIR}/../resources/vulkan")
    add_executable(spk_host_ai_runtime ../tests/host_ai_runtime.cpp ../src/core/json.cpp)
    target_compile_features(spk_host_ai_runtime PRIVATE cxx_std_20)
    target_link_libraries(spk_host_ai_runtime PRIVATE spk_host_ai)
    if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
        target_link_options(spk_host_ai_runtime PRIVATE -static)
    endif()
    add_test(NAME spk_host_ai_runtime COMMAND spk_host_ai_runtime)
    if(WIN32 OR CMAKE_SYSTEM_NAME STREQUAL "Linux")
        add_executable(spk_host_ort_smoke ../tests/host_ort_smoke.cpp)
        target_link_libraries(spk_host_ort_smoke PRIVATE spk_host_ai)
        if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
            target_link_options(spk_host_ort_smoke PRIVATE -static)
        endif()
    endif()
    add_executable(spk_host_inpaint_worker ../tests/host_inpaint_worker.cpp ../src/core/json.cpp)
    target_compile_features(spk_host_inpaint_worker PRIVATE cxx_std_20)
    target_link_libraries(spk_host_inpaint_worker PRIVATE spk_host_ai)
    if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
        target_link_options(spk_host_inpaint_worker PRIVATE -static)
    endif()
    add_dependencies(spk_host_inpaint_worker clearroll-inpaint-worker)
    add_test(NAME spk_host_inpaint_worker COMMAND spk_host_inpaint_worker "$<TARGET_FILE:clearroll-inpaint-worker>")
    add_executable(spk_host_retouch ../tests/host_retouch.cpp retouch_pipeline.cpp segmentation_model.cpp local_adjust.cpp subject_mask.cpp ../src/core/json.cpp)
    target_compile_features(spk_host_retouch PRIVATE cxx_std_20)
    target_link_libraries(spk_host_retouch PRIVATE spk_host_ai)
    if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
        target_link_options(spk_host_retouch PRIVATE -static)
    endif()
    add_test(NAME spk_host_retouch COMMAND spk_host_retouch "${CMAKE_CURRENT_BINARY_DIR}/retouch-tests")
    add_executable(spk_host_pair_source ../tests/host_pair_source.cpp pair_source.cpp platform.cpp)
    target_compile_features(spk_host_pair_source PRIVATE cxx_std_20)
    target_include_directories(spk_host_pair_source PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}/../src")
    target_link_libraries(spk_host_pair_source PRIVATE spektralab_core)
    if(WIN32)
        target_link_libraries(spk_host_pair_source PRIVATE shell32)
    endif()
    if(SPEKTRALAB_STATIC_RUNTIME AND CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
        target_link_options(spk_host_pair_source PRIVATE -static-libstdc++ -static-libgcc)
        if(MINGW)
            target_link_options(spk_host_pair_source PRIVATE -static)
        endif()
    endif()
    add_test(NAME spk_host_pair_source COMMAND spk_host_pair_source)
    add_executable(spk_host_codecs ../tests/host_codecs.cpp output.cpp output_codecs.cpp platform.cpp stb_impl.cpp
        image_io.cpp input_formats.cpp lens_correction.cpp lens_db.cpp camera_profile.cpp color_calibration.cpp
        dng_opcodes.cpp tiff_ifd.cpp white_balance.cpp)
    target_compile_features(spk_host_codecs PRIVATE cxx_std_20)
    target_include_directories(spk_host_codecs PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}/../include"
        "${CMAKE_CURRENT_SOURCE_DIR}/../src" "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/stb")
    target_link_libraries(spk_host_codecs PRIVATE spk_image_io spk_libraw spektralab_engine spektralab_core spk_codec_jpeg spk_codec_png spk_codec_webpmux spk_codec_avif spk_codec_jxl spk_input_codecs spk_lens)
    if(WIN32)
        target_link_libraries(spk_host_codecs PRIVATE shell32)
    endif()
    if(SPEKTRALAB_STATIC_RUNTIME AND CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
        target_link_options(spk_host_codecs PRIVATE -static-libstdc++ -static-libgcc)
        if(MINGW)
            target_link_options(spk_host_codecs PRIVATE -static)
        endif()
    endif()
    add_test(NAME spk_host_codecs COMMAND spk_host_codecs "${CMAKE_CURRENT_SOURCE_DIR}/../resources"
        "${CMAKE_CURRENT_BINARY_DIR}/codec-test-output")
    add_test(NAME spk_monitor_icc_reference COMMAND spk_host_codecs
        "${CMAKE_CURRENT_SOURCE_DIR}/../resources" --monitor-icc)
endif()
if(WIN32)
    target_link_libraries(clearroll-host PRIVATE ws2_32 shell32)
endif()
if(SPEKTRALAB_STATIC_RUNTIME AND CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_link_options(clearroll-host PRIVATE -static-libstdc++ -static-libgcc)
    if(MINGW)
        target_link_options(clearroll-host PRIVATE -static)
    endif()
endif()

add_executable(clearroll-inpaint-worker
    inpaint_worker_main.cpp
    ai/sd_inpaint.cpp
    platform.cpp
    stb_impl.cpp
    ../src/core/json.cpp
)
target_compile_features(clearroll-inpaint-worker PRIVATE cxx_std_20)
target_include_directories(clearroll-inpaint-worker PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${CMAKE_CURRENT_SOURCE_DIR}/../include"
    "${CMAKE_CURRENT_SOURCE_DIR}/../src"
    "${CMAKE_CURRENT_SOURCE_DIR}/../src/core"
    "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/stb")
if(WIN32)
    target_link_libraries(clearroll-inpaint-worker PRIVATE shell32)
else()
    target_link_libraries(clearroll-inpaint-worker PRIVATE ${CMAKE_DL_LIBS})
endif()
if(SPEKTRALAB_STATIC_RUNTIME AND CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_link_options(clearroll-inpaint-worker PRIVATE -static-libstdc++ -static-libgcc)
    if(MINGW)
        target_link_options(clearroll-inpaint-worker PRIVATE -static)
    endif()
endif()
add_dependencies(clearroll-host clearroll-inpaint-worker)
# Windows only. Compares ISNet on the CPU provider and DirectML for one image.
# It is a developer tool, not an installer file and not a ctest: DirectML needs
# a GPU, and the model is the LFS file under resources_product/segmentation.
# A host build compiles it (the cross CI builds the host) so a broken include
# fails there rather than on the owner's machine.
if(WIN32)
    add_executable(spk_segment_bench ../tools/segment_bench.cpp
        segmentation_model.cpp local_adjust.cpp subject_mask.cpp ../src/core/json.cpp)
    target_compile_features(spk_segment_bench PRIVATE cxx_std_20)
    target_include_directories(spk_segment_bench PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/../include"
        "${CMAKE_CURRENT_SOURCE_DIR}/../src"
        "${CMAKE_CURRENT_SOURCE_DIR}/../src/core"
        "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/onnxruntime/include"
        "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/stb")
    target_link_libraries(spk_segment_bench PRIVATE spk_host_ai shell32)
    if(SPEKTRALAB_STATIC_RUNTIME AND CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
        target_link_options(spk_segment_bench PRIVATE -static-libstdc++ -static-libgcc)
        if(MINGW)
            target_link_options(spk_segment_bench PRIVATE -static)
        endif()
    endif()
    add_dependencies(clearroll-host spk_segment_bench)
endif()
