# The portable engine and Vulkan backend for Linux and Windows.
# Windows builds may use native MinGW/MSVC or cross-compiled MinGW-w64.
#
# Dependencies (all pinned, all fetched into the gitignored build/deps by
# engine/setup-deps.sh, none downloaded by CMake itself):
#   SPEKTRALAB_VULKAN_HEADERS   Khronos Vulkan-Headers include dir (default:
#                               build/deps/Vulkan-Headers/include, else the
#                               system's / $VULKAN_SDK's)
#   SPEKTRALAB_LIBRAW_SOURCE    LibRaw 0.22.3 source tree (RAW decode)
# The Vulkan loader is never linked: engine/third_party/volk opens it at run
# time. glslangValidator compiles the kernels to SPIR-V at build time.
# The Metal reference engine builds with build.sh. For parity
# work only, SPEKTRALAB_VULKAN_ON_APPLE=ON builds the Vulkan backend on macOS
# through MoltenVK: every source then takes the portable (non-Apple) path,
# selected by SPK_VULKAN_BACKEND, so the Mac can grade Vulkan against Metal on
# identical input. Off Apple nothing changes.
# State the language standard instead of inheriting each compiler's default
# (MSVC defaults to C++14 and rejects C++17+ constructs such as nested
# namespace definitions in src/io/raw_camera.hpp). Extensions stay on so
# MinGW/GCC builds keep gnu++20 alongside the cxx_std_20 target features.
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS ON)

option(SPEKTRALAB_ENABLE_AVX2 "Enable AVX2 SIMD instructions on x86_64 builds" ON)
option(SPEKTRALAB_ENABLE_LTO "Enable Link-Time Optimization (IPO/LTO) in Release builds" ON)

if(SPEKTRALAB_ENABLE_AVX2 AND CMAKE_SYSTEM_PROCESSOR MATCHES "^(x86_64|AMD64|amd64)$")
    if(MSVC)
        add_compile_options(/arch:AVX2)
        message(STATUS "CPU SIMD: AVX2 enabled (MSVC /arch:AVX2)")
    elseif(CMAKE_CXX_COMPILER_ID STREQUAL "GNU" AND WIN32)
        # MinGW-w64 GCC + Windows SEH ABI emits 32-byte vmovdqa %ymm spills
        # onto 16-byte aligned stack slots (GCC PR54412); stay on SSE4.2 XMM.
        add_compile_options(-msse4.2)
        message(STATUS "CPU SIMD: SSE4.2 enabled (AVX2 skipped on MinGW-w64 GCC due to GCC PR54412)")
    elseif(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
        add_compile_options(-mavx2)
        message(STATUS "CPU SIMD: AVX2 enabled (-mavx2)")
    endif()
endif()

if(SPEKTRALAB_ENABLE_LTO AND CMAKE_BUILD_TYPE MATCHES "^(Release|RelWithDebInfo)$")
    include(CheckIPOSupported)
    check_ipo_supported(RESULT spk_ipo_supported OUTPUT spk_ipo_error LANGUAGES C CXX)
    if(spk_ipo_supported)
        set(CMAKE_INTERPROCEDURAL_OPTIMIZATION ON)
        if(CMAKE_CXX_COMPILER_ID MATCHES "Clang" AND NOT WIN32)
            find_program(SPK_LLD ld.lld)
            if(SPK_LLD)
                add_link_options(-fuse-ld=lld)
            endif()
        endif()
        message(STATUS "Link-Time Optimization (IPO/LTO): ON")
    else()
        message(STATUS "Link-Time Optimization (IPO/LTO): unavailable (${spk_ipo_error})")
    endif()
endif()

option(SPEKTRALAB_VULKAN_ON_APPLE "Build the Vulkan backend on macOS (MoltenVK), for parity tests" OFF)
if(NOT APPLE OR SPEKTRALAB_VULKAN_ON_APPLE)
    set(SPEKTRALAB_PORTABLE_BACKEND ON)
    add_compile_definitions(SPK_VULKAN_BACKEND=1)
else()
    set(SPEKTRALAB_PORTABLE_BACKEND OFF)
endif()

add_library(spektralab_core STATIC
    src/core/blob.cpp
    src/core/cam16.cpp
    src/core/camera_ssf.cpp
    src/core/colour.cpp
    src/core/curves.cpp
    src/core/digital_intermediate.cpp
    src/core/diffusion_psf.cpp
    src/core/fuji_fourth_layer.cpp
    src/core/hanatos.cpp
    src/core/json.cpp
    src/core/latitude_fit.cpp
    src/core/minilab.cpp
    src/core/negative_hue.cpp
    src/core/numeric.cpp
    src/core/params.cpp
    src/core/print_lut.cpp
    src/core/printing.cpp
    src/core/profile.cpp
    src/core/reciprocity.cpp
    src/core/setup_cache.cpp
    src/core/silver_spectra.cpp
    src/core/spectral.cpp
)
target_compile_features(spektralab_core PUBLIC cxx_std_20)
target_include_directories(spektralab_core PUBLIC
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/src/core>
)
set_target_properties(spektralab_core PROPERTIES POSITION_INDEPENDENT_CODE ON)

set(SPEKTRALAB_REPO_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/.." CACHE INTERNAL "")
set(SPEKTRALAB_DEPS_DIR "${SPEKTRALAB_REPO_ROOT}/build/deps" CACHE PATH
    "Directory engine/setup-deps.sh fetched the pinned dependencies into")

# These translation units are platform-neutral, but linking them into a
# runnable engine still requires an implementation of gpu::Gpu.
add_library(spektralab_pipeline OBJECT
    src/pipeline/bayer_highlight_guide.cpp
    src/pipeline/blur.cpp
    src/pipeline/engine.cpp
    src/pipeline/pipeline.cpp
    src/pipeline/scene_latitude.cpp
)
set_target_properties(spektralab_pipeline PROPERTIES POSITION_INDEPENDENT_CODE ON)
if(NOT SPEKTRALAB_PORTABLE_BACKEND)
    target_sources(spektralab_pipeline PRIVATE
        src/pipeline/contrast_mask.cpp src/pipeline/overscan.cpp)
else()
    target_sources(spektralab_pipeline PRIVATE src/pipeline/contrast_mask.cpp src/pipeline/view_process.cpp src/pipeline/view_resize.cpp
        src/pipeline/overscan.cpp src/pipeline/imprint_raster.cpp)
    include(cmake/ImprintFonts.cmake)
endif()
target_link_libraries(spektralab_pipeline PRIVATE spektralab_core)
target_include_directories(spektralab_pipeline PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
    "${CMAKE_CURRENT_SOURCE_DIR}/src"
)

if(BUILD_TESTING)
    if(WIN32)
        # Exercise resource opens without a Vulkan device (also under Wine).
        add_executable(spk_resource_paths tests/resource_paths.cpp)
        target_link_libraries(spk_resource_paths PRIVATE spektralab_core)
        add_test(NAME spk_resource_paths COMMAND spk_resource_paths
            "${CMAKE_CURRENT_SOURCE_DIR}/resources"
            "${CMAKE_CURRENT_BINARY_DIR}/resource-path-tests")
    endif()

    add_executable(spk_dump_json tests/dump_json.cpp)
    target_link_libraries(spk_dump_json PRIVATE spektralab_core)
    add_test(NAME spk_core_schema
        COMMAND spk_dump_json "${CMAKE_CURRENT_SOURCE_DIR}/resources")

    add_executable(spk_dump_setup tests/dump_setup.cpp)
    target_link_libraries(spk_dump_setup PRIVATE spektralab_core)
    target_include_directories(spk_dump_setup PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/tests")
    add_test(NAME spk_core_setup
        COMMAND spk_dump_setup "${CMAKE_CURRENT_SOURCE_DIR}/resources"
                "${CMAKE_CURRENT_BINARY_DIR}/setup.dat"
                "${CMAKE_CURRENT_BINARY_DIR}/setup.idx")

    # API-SPEC §21.5, macOS 2.x: the diffusion filter's host tables against the
    # oracle's numbers (`diffusion_psf.cpp` comment says where they come from).
    add_executable(spk_diffusion_psf tests/diffusion_psf.cpp)
    target_link_libraries(spk_diffusion_psf PRIVATE spektralab_core)
    add_test(NAME spk_diffusion_psf COMMAND spk_diffusion_psf)

    add_executable(spk_phase2_core tests/phase2_core.cpp)
    target_link_libraries(spk_phase2_core PRIVATE spektralab_core)
    add_test(NAME spk_phase2_core COMMAND spk_phase2_core
        "${CMAKE_CURRENT_SOURCE_DIR}/resources" "${CMAKE_CURRENT_SOURCE_DIR}/resources_product")

    add_executable(spk_phase3_core tests/phase3_core.cpp)
    target_link_libraries(spk_phase3_core PRIVATE spektralab_core)
    add_test(NAME spk_phase3_core COMMAND spk_phase3_core "${CMAKE_CURRENT_SOURCE_DIR}/resources")
endif()

add_executable(spk_bake_minilab tools/bake_minilab_lut.cpp)
target_link_libraries(spk_bake_minilab PRIVATE spektralab_core)

if(SPEKTRALAB_PORTABLE_BACKEND)
    option(SPEKTRALAB_BUILD_NATIVE_RAW "Build LibRaw decode, the image writer and the RAW tools" OFF)
    option(SPEKTRALAB_BUILD_HOST "Build engine/host: spektralab-host (needs SPEKTRALAB_BUILD_NATIVE_RAW)" OFF)
    option(SPEKTRALAB_BUILD_DESKTOP "Build the minimal native Windows RAW viewer (Windows only)" ON)
    option(SPEKTRALAB_REQUIRE_VULKAN "Fail configuration when the Vulkan toolchain is missing" OFF)
    option(SPEKTRALAB_BUILD_TEST_DLL "Build the C ABI shared library used by parity tests" ${BUILD_TESTING})
    option(SPEKTRALAB_STATIC_RUNTIME "Link libstdc++/libgcc (and winpthread) statically into executables" OFF)

    # Headers: the pinned Khronos tree when setup-deps.sh fetched it, else an
    # installed SDK or the system's. Only headers -- volk loads the loader.
    # Accept the older SPEKTRALAB_VULKAN_INCLUDE_DIR cache option.
    if(SPEKTRALAB_VULKAN_INCLUDE_DIR AND NOT SPEKTRALAB_VULKAN_HEADERS)
        set(SPEKTRALAB_VULKAN_HEADERS "${SPEKTRALAB_VULKAN_INCLUDE_DIR}" CACHE PATH
            "Vulkan headers directory" FORCE)
    endif()
    find_path(SPEKTRALAB_VULKAN_HEADERS vulkan/vulkan_core.h
        HINTS "${SPEKTRALAB_DEPS_DIR}/Vulkan-Headers/include" "$ENV{VULKAN_SDK}/Include"
              "$ENV{VULKAN_SDK}/include"
        NO_CMAKE_FIND_ROOT_PATH)
    find_program(SPEKTRALAB_GLSLANG NAMES glslangValidator glslang
        HINTS "$ENV{VULKAN_SDK}/Bin" "$ENV{VULKAN_SDK}/bin")

    if(SPEKTRALAB_VULKAN_HEADERS AND SPEKTRALAB_GLSLANG)
        # volk, compiled once as C, with the platform's loader name built in.
        add_library(spk_volk STATIC third_party/volk/volk.c)
        set_target_properties(spk_volk PROPERTIES POSITION_INDEPENDENT_CODE ON LINKER_LANGUAGE C)
        target_include_directories(spk_volk PUBLIC
            "${CMAKE_CURRENT_SOURCE_DIR}/third_party/volk" "${SPEKTRALAB_VULKAN_HEADERS}")
        if(NOT WIN32)
            target_link_libraries(spk_volk PUBLIC ${CMAKE_DL_LIBS})
        endif()

        set(vulkan_resource_dir "${CMAKE_CURRENT_BINARY_DIR}/resources")
        set(vulkan_shader_dir "${vulkan_resource_dir}/vulkan")
        set(layer2_source "${CMAKE_CURRENT_SOURCE_DIR}/src/shaders/shared/layer2_linear.slang")
        file(READ "${layer2_source}" layer2_text)
        string(REPLACE "\r\n" "\n" layer2_text "${layer2_text}")
        string(SHA256 layer2_hash "${layer2_text}")
        foreach(layer2_kernel IN ITEMS spk_view_grade_linear spk_view_local_linear spk_clarity_grid)
            set(layer2_glsl "${CMAKE_CURRENT_SOURCE_DIR}/src/shaders/vulkan/${layer2_kernel}.comp")
            set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${layer2_source}" "${layer2_glsl}")
            file(STRINGS "${layer2_glsl}" layer2_header LIMIT_COUNT 3)
            if(NOT "// Source SHA256: ${layer2_hash}" IN_LIST layer2_header)
                message(FATAL_ERROR "Regenerate ${layer2_kernel}.comp with engine/tools/bake_layer2.py")
            endif()
        endforeach()
        set(SPEKTRALAB_VULKAN_KERNELS
            spk_math_probe spk_split_probe spk_take_rgb spk_matmul3 spk_stride_sample
            spk_affine3 spk_tc_b spk_lut2d_cubic spk_sep_fir_acc spk_iir_df_acc
            spk_sep_fir_h_tiled spk_sep_fir_v_tiled spk_iir_h_tiled
            spk_lincomb3 spk_log10_guarded spk_exp10 spk_curves
            spk_couplers_correction spk_couplers_langmuir spk_couplers_receiver_sub spk_spectral_epilogue
            spk_print_exposure spk_optical_dodge_burn spk_cam16ucs_compress
            spk_cctf_encode_matrix spk_to_rgba16
            spk_view_grade spk_view_grade_float spk_view_grade_di spk_view_geometry spk_view_pack spk_view_cam16 spk_view_pair spk_view_local_adjust
            spk_view_grade_linear spk_view_geometry_linear spk_view_local_linear spk_clarity_grid
            spk_grain_layers spk_grain_layer_one spk_grain_layer_delta spk_grain_boolean_disc spk_grain_simple spk_print_grain
            spk_lognormal_field spk_rng_probe spk_mul spk_glare_add spk_saunderson spk_reciprocity
            spk_reduce_max spk_boost spk_highlight_headroom spk_bw_correct spk_edr spk_cctf_decode
            spk_zoom_bilinear_mirror spk_geometry_resample_df spk_view_resize
            spk_lut3d_trilinear spk_di_normalise spk_di_encode spk_scene_latitude
            spk_overscan_canvas spk_overscan_add_mask spk_overscan_film_present spk_overscan_light
            spk_mask_reduce spk_mask_epilogue
            spk_negative_hue spk_minilab
            spk_lens_tca spk_lens_loca_share spk_lens_loca_mix spk_lens_down2 spk_lens_line
            spk_lens_vignette spk_lens_warp
            spk_pyr_down_h spk_pyr_down_v spk_pyr_up_acc
            spk_scene_curve spk_bayer_demosaic spk_bayer_highlights spk_bayer_highlights_guided
            spk_bayer_guide_seed spk_bayer_guide_reduce spk_bayer_guide_init spk_bayer_guide_relax
            spk_bayer_rcd_direction spk_bayer_rcd_green spk_bayer_rcd_opposite
            spk_bayer_rcd_finish spk_bayer_rcd_rgb_strip spk_bayer_chroma_denoise spk_bayer_chroma_defringe
            spk_upsample_expose spk_log_curves spk_print_expose_develop
            spk_di_fused spk_xyz_to_rgb_cam16 spk_edr_cctf spk_cctf_decode_matmul3
            spk_scanner_backend spk_retouch_blend
            spk_lut2d_cubic_image spk_upsample_expose_image spk_minilab_image
            spk_minilab_image_linear
            CACHE INTERNAL "")
        set(vulkan_spirv)
        include(cmake/VulkanPushBindings.cmake)
        set(vulkan_generated "${CMAKE_CURRENT_BINARY_DIR}/generated/vulkan")
        file(MAKE_DIRECTORY "${vulkan_generated}")
        set(vulkan_push_entries "")
        set(SPEKTRALAB_VULKAN_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/src/shaders/vulkan"
            CACHE PATH "Vulkan shader sources (the Debug watcher uses a private copy)")
        file(GLOB vulkan_includes CONFIGURE_DEPENDS "${SPEKTRALAB_VULKAN_SOURCE_DIR}/*.glsl")
        foreach(kernel ${SPEKTRALAB_VULKAN_KERNELS})
            set(shader_name "${kernel}")
            set(shader_flags)
            if(kernel STREQUAL "spk_view_geometry_linear")
                set(shader_name "spk_view_geometry")
                list(APPEND shader_flags -DSPK_LINEAR_GEOMETRY=1)
            elseif(kernel STREQUAL "spk_bayer_chroma_defringe")
                set(shader_name "spk_bayer_chroma_denoise")
                list(APPEND shader_flags -DSPK_DEFRINGE=1)
            elseif(kernel STREQUAL "spk_bayer_highlights_guided")
                set(shader_name "spk_bayer_highlights")
                list(APPEND shader_flags -DSPK_GUIDED_HIGHLIGHTS=1)
            elseif(kernel MATCHES "^spk_bayer_guide_(seed|reduce|init|relax)$")
                set(shader_name "spk_bayer_guide")
                list(APPEND shader_flags -DGUIDE_${CMAKE_MATCH_1})
            elseif(kernel MATCHES "^spk_bayer_rcd_(direction|green|opposite|finish|rgb_strip)$")
                set(shader_name "spk_bayer_rcd")
                list(APPEND shader_flags -DRCD_${CMAKE_MATCH_1})
            elseif(kernel MATCHES "_image(_linear)?$")
                string(REGEX REPLACE "_image(_linear)?$" "" shader_name "${kernel}")
                list(APPEND shader_flags -DSPK_LUT_IMAGE=1)
                if(kernel MATCHES "_linear$")
                    list(APPEND shader_flags -DSPK_LUT_LINEAR=1)
                endif()
            endif()
            set(shader "${SPEKTRALAB_VULKAN_SOURCE_DIR}/${shader_name}.comp")
            set(spirv "${vulkan_shader_dir}/${kernel}.spv")
            add_custom_command(OUTPUT "${spirv}"
                COMMAND "${CMAKE_COMMAND}" -E make_directory "${vulkan_shader_dir}"
                COMMAND "${SPEKTRALAB_GLSLANG}" -V --target-env vulkan1.0 ${shader_flags}
                        "-I${SPEKTRALAB_VULKAN_SOURCE_DIR}"
                        -o "${spirv}" "${shader}"
                DEPENDS "${shader}" ${vulkan_includes}
                VERBATIM)
            list(APPEND vulkan_spirv "${spirv}")
            foreach(profile IN ITEMS PUSH COMPACT MINIMAL)
                if(NOT SPK_${profile}_${shader_name})
                    continue()
                endif()
                string(TOLOWER "${profile}" suffix)
                set(variant "${kernel}_${suffix}")
                set(push_source "${vulkan_generated}/${variant}.comp")
                set(push_spirv "${vulkan_shader_dir}/${variant}.spv")
                set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${shader}")
                spk_vulkan_push_source("${shader}" "${push_source}" "${kernel}" "${variant}" ${SPK_${profile}_${shader_name}})
                string(APPEND vulkan_push_entries "${SPK_PUSH_ENTRY}")
                if(NOT EXISTS "${push_source}")
                    message(FATAL_ERROR "Missing generated Vulkan push shader ${variant}")
                endif()
                add_custom_command(OUTPUT "${push_spirv}"
                    COMMAND "${CMAKE_COMMAND}" -E make_directory "${vulkan_shader_dir}"
                    COMMAND "${SPEKTRALAB_GLSLANG}" -V --target-env vulkan1.2 ${shader_flags}
                            "-I${SPEKTRALAB_VULKAN_SOURCE_DIR}"
                            -o "${push_spirv}" "${push_source}"
                    DEPENDS "${push_source}" ${vulkan_includes}
                    VERBATIM)
                list(APPEND vulkan_spirv "${push_spirv}")
            endforeach()
        endforeach()
        file(CONFIGURE OUTPUT "${vulkan_generated}/vulkan_push_layout.inc" CONTENT "${vulkan_push_entries}" @ONLY)
        set(SPEKTRALAB_VULKAN_SPIRV ${vulkan_spirv} CACHE INTERNAL "")
        add_custom_target(spektralab_vulkan_shaders DEPENDS ${vulkan_spirv})
        add_custom_target(spektralab_vulkan_resources
            COMMAND "${CMAKE_COMMAND}" -E copy_directory
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources" "${vulkan_resource_dir}"
            # Product profiles overlay only the staged directory. The original
            # spektrafilm resources stay byte-identical and separately attributed.
            COMMAND "${CMAKE_COMMAND}" -E copy_directory
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/profiles" "${vulkan_resource_dir}/profiles"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/NOTICE.md" "${vulkan_resource_dir}/Product-profiles-NOTICE.md"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/fonts/LICENSE" "${vulkan_resource_dir}/Imprint-fonts-LICENSE.txt"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/fonts/DejaVu-LICENSE" "${vulkan_resource_dir}/Imprint-mono-font-DejaVu-LICENSE.txt"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/third_party/stb/LICENSE" "${vulkan_resource_dir}/stb-LICENSE.txt"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/paper_grades.json" "${vulkan_resource_dir}/paper_grades.json"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/neutral_print_filters.json" "${vulkan_resource_dir}/product-neutral-print-filters.json"
            COMMAND "${CMAKE_COMMAND}" -E make_directory
                    "${vulkan_resource_dir}/fonts"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/fonts/LiberationSans-Bold.ttf" "${vulkan_resource_dir}/fonts/LiberationSans-Bold.ttf"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/fonts/PatrickHand-Regular.ttf" "${vulkan_resource_dir}/fonts/PatrickHand-Regular.ttf"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/fonts/PatrickHand-OFL.txt" "${vulkan_resource_dir}/PatrickHand-OFL.txt"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/fonts/MaShanZheng-Regular.ttf" "${vulkan_resource_dir}/fonts/MaShanZheng-Regular.ttf"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/fonts/MaShanZheng-OFL.txt" "${vulkan_resource_dir}/MaShanZheng-OFL.txt"
            COMMAND "${CMAKE_COMMAND}" -E make_directory
                    "${vulkan_resource_dir}/segmentation"
            COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${CMAKE_CURRENT_SOURCE_DIR}/resources_product/segmentation/NOTICE.md" "${vulkan_resource_dir}/segmentation/NOTICE.md"
            COMMAND "${CMAKE_COMMAND}" -E copy_directory
                    "${CMAKE_CURRENT_SOURCE_DIR}/../assets/DI" "${vulkan_resource_dir}/DI"
            DEPENDS ${vulkan_spirv}
            VERBATIM)

        add_library(spektralab_engine STATIC
            $<TARGET_OBJECTS:spektralab_pipeline>
            src/gpu/vulkan_gpu.cpp)
        target_compile_features(spektralab_engine PUBLIC cxx_std_20)
        target_compile_definitions(spektralab_engine PRIVATE "$<$<CONFIG:Debug>:CLEARROLL_DEV_SHADER_RELOAD>")
        target_include_directories(spektralab_engine PRIVATE
            "${CMAKE_CURRENT_SOURCE_DIR}/include"
            "${CMAKE_CURRENT_SOURCE_DIR}/src"
            "${CMAKE_CURRENT_SOURCE_DIR}/third_party/vma"
            "${vulkan_generated}")
        target_link_libraries(spektralab_engine PUBLIC spektralab_core spk_volk)
        if(NOT WIN32)
            find_package(Threads REQUIRED)
            target_link_libraries(spektralab_engine PUBLIC Threads::Threads)
        endif()
        add_dependencies(spektralab_engine spektralab_vulkan_resources)

        if(SPEKTRALAB_BUILD_NATIVE_RAW)
            include(cmake/LibRaw.cmake)
            add_library(spk_image_io STATIC src/io/raw_decoder.cpp src/io/raw_headroom.cpp src/io/image_writer.cpp
                src/io/dng_color_calibration.cpp)
            target_compile_features(spk_image_io PUBLIC cxx_std_20)
            target_include_directories(spk_image_io PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/src")
            # The DNG calibration maths uses spk::Mat3 and the row_major /
            # transposed marshalling helpers from core/numeric.hpp.
            target_link_libraries(spk_image_io PRIVATE spk_libraw spektralab_core)
            if(WIN32)
                # Win32-only RAW-to-TIFF tool; engine/host is the portable host.
                add_executable(spk_raw_render tools/raw_render.cpp)
                target_include_directories(spk_raw_render PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
                target_link_libraries(spk_raw_render PRIVATE spk_image_io spektralab_engine)
                if(MINGW)
                    target_link_options(spk_raw_render PRIVATE -municode)
                endif()
            endif()
            if(SPEKTRALAB_BUILD_HOST)
                add_subdirectory(host)
            endif()
            if(WIN32 AND SPEKTRALAB_BUILD_DESKTOP)
                add_library(spk_desktop_host STATIC src/desktop/preview_host.cpp)
                target_compile_features(spk_desktop_host PUBLIC cxx_std_20)
                target_include_directories(spk_desktop_host PUBLIC
                    "${CMAKE_CURRENT_SOURCE_DIR}/src" "${CMAKE_CURRENT_SOURCE_DIR}/include")
                target_link_libraries(spk_desktop_host PUBLIC spk_image_io spektralab_engine)
                add_executable(SpektraLab WIN32 tools/windows_preview.cpp)
                target_link_libraries(SpektraLab PRIVATE spk_desktop_host comctl32 comdlg32 shell32 gdi32 user32)
                if(MINGW)
                    # MinGW defaults to WINVER 0x0601, which hides the DPI APIs this
                    # host calls (GetDpiForWindow, SetProcessDpiAwarenessContext).
                    target_compile_definitions(SpektraLab PRIVATE WINVER=0x0A00 _WIN32_WINNT=0x0A00)
                endif()
                file(MAKE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/licenses")
                foreach(notice LICENSE SPEKTRAFILM_LICENSE.txt)
                    configure_file("${CMAKE_CURRENT_SOURCE_DIR}/../license/${notice}" "licenses/${notice}" COPYONLY)
                endforeach()
                if(MINGW)
                    target_link_options(SpektraLab PRIVATE -municode)
                endif()
                if(BUILD_TESTING)
                    add_executable(spk_desktop_preview_test tests/desktop_preview.cpp)
                    target_link_libraries(spk_desktop_preview_test PRIVATE spk_desktop_host)
                    add_test(NAME spk_desktop_preview COMMAND spk_desktop_preview_test)
                endif()
            endif()
            if(BUILD_TESTING)
                if(WIN32)
                    # The transactional sRGB TIFF writer is a Win32-handle
                    # implementation; the host has its own portable writers.
                    add_executable(spk_image_writer_test tests/image_writer_test.cpp)
                    target_link_libraries(spk_image_writer_test PRIVATE spk_image_io)
                    add_test(NAME spk_image_writer COMMAND spk_image_writer_test
                        "${CMAKE_CURRENT_SOURCE_DIR}/resources/io/sRGB.icc"
                        "${CMAKE_CURRENT_BINARY_DIR}/writer-test")
                endif()
                add_executable(spk_raw_decoder_errors tests/raw_decoder_errors.cpp)
                target_link_libraries(spk_raw_decoder_errors PRIVATE spk_image_io)
                add_test(NAME spk_raw_decoder_errors COMMAND spk_raw_decoder_errors
                    "${CMAKE_CURRENT_BINARY_DIR}/raw-errors")
                add_executable(spk_raw_metadata_link tests/raw_metadata_link.cpp)
                add_executable(spk_raw_camera tests/raw_camera.cpp)
                target_link_libraries(spk_raw_camera PRIVATE spk_libraw)
                add_test(NAME spk_raw_camera COMMAND spk_raw_camera)
                target_link_libraries(spk_raw_metadata_link PRIVATE spk_libraw)
                add_test(NAME spk_raw_metadata_link COMMAND spk_raw_metadata_link)
                add_executable(spk_raw_headroom tests/raw_headroom.cpp)
                target_link_libraries(spk_raw_headroom PRIVATE spk_image_io)
                add_test(NAME spk_raw_headroom COMMAND spk_raw_headroom)
                find_package(Python3 QUIET COMPONENTS Interpreter)
                if(Python3_Interpreter_FOUND)
                    add_test(NAME spk_raw_sensor_clipping COMMAND "${Python3_EXECUTABLE}"
                        "${CMAKE_CURRENT_SOURCE_DIR}/tests/raw_sensor_clipping.py" "$<TARGET_FILE:spk_raw_headroom>")
                endif()
                add_executable(spk_raw_threads tests/raw_threads.cpp)
                target_link_libraries(spk_raw_threads PRIVATE spk_image_io spk_libraw)
                add_test(NAME spk_raw_threads COMMAND spk_raw_threads)
                # WP-3I: the DNG dual-illuminant maths (interpolation weight,
                # MapWhiteMatrix, NeutralToXY, PCS/camera matrices, gain) with
                # synthetic matrices; no RAW fixture and no pixel path.
                add_executable(spk_dual_illuminant tests/gpu_dual_illuminant.cpp)
                target_link_libraries(spk_dual_illuminant PRIVATE spk_image_io)
                add_test(NAME spk_dual_illuminant COMMAND spk_dual_illuminant)
                # WP-3I independent verification (t5), registered here so it no
                # longer depends on the one-off runner under build/wp3i/.
                # `wp3i_math_verify.cpp` re-derives every expected value from
                # the frozen contract with an independent float64 reference and
                # compares it with the product's own functions; it links the
                # host's .dcp/opcode/colour sources directly (the same subset
                # spk_host_dng_opcodes uses) so no host binary is needed.
                add_executable(spk_wp3i_math_verify tests/wp3i_math_verify.cpp
                    host/camera_profile.cpp host/color_calibration.cpp
                    host/decode_wire.cpp host/dng_opcodes.cpp
                    host/lens_correction.cpp host/lens_db.cpp host/platform.cpp
                    host/white_balance.cpp src/core/json.cpp)
                target_compile_features(spk_wp3i_math_verify PRIVATE cxx_std_20)
                target_include_directories(spk_wp3i_math_verify PRIVATE
                    "${CMAKE_CURRENT_SOURCE_DIR}/host"
                    "${CMAKE_CURRENT_SOURCE_DIR}/src"
                    "${CMAKE_CURRENT_SOURCE_DIR}/src/core")
                target_link_libraries(spk_wp3i_math_verify PRIVATE spk_image_io spk_libraw)
                if(WIN32)
                    target_link_libraries(spk_wp3i_math_verify PRIVATE shell32)
                endif()
                if(MINGW AND SPEKTRALAB_STATIC_RUNTIME)
                    target_link_options(spk_wp3i_math_verify PRIVATE -static)
                endif()
                # The fixtures are deterministic (no timestamps/randomness) and
                # written by tests/wp3i_fixtures.py; the math suite consumes the
                # directory.
                set(spk_wp3i_fixture_dir "${CMAKE_CURRENT_BINARY_DIR}/wp3i-fixtures")
                if(Python3_Interpreter_FOUND)
                    add_test(NAME spk_wp3i_fixtures COMMAND "${Python3_EXECUTABLE}"
                        "${CMAKE_CURRENT_SOURCE_DIR}/tests/wp3i_fixtures.py"
                        --out "${spk_wp3i_fixture_dir}")
                    set_tests_properties(spk_wp3i_fixtures PROPERTIES
                        FIXTURES_SETUP spk_wp3i_fixtures)
                    add_test(NAME spk_wp3i_math_verify COMMAND spk_wp3i_math_verify
                        "${spk_wp3i_fixture_dir}")
                    set_tests_properties(spk_wp3i_math_verify PROPERTIES
                        FIXTURES_REQUIRED spk_wp3i_fixtures)
                    # `tests/wp3i_verify.py` is the host-IPC half of the same
                    # verification (metadata blocks, opt-in pixel effects,
                    # default-path identity). t15 left it unregistered because
                    # clearroll-host twice closed stdout (2/9 runs) while opening
                    # `dual_warm.dng` with `color_calibration=dng-dual`; t16
                    # could not reproduce it in 600 runs and gave the host a
                    # fatal-error report (stderr exception code + opt-in
                    # minidump entry, `CLEARROLL_HOST_CRASH_DUMP_DIR`) so the
                    # next occurrence is diagnosable instead of a bare EOF.
                    # RESOURCE_LOCK keeps it serial with the other GPU tests
                    # (the t5 flake was observed while the machine was loaded).
                    add_test(NAME spk_wp3i_host_verify COMMAND
                        "${Python3_EXECUTABLE}"
                        "${CMAKE_CURRENT_SOURCE_DIR}/tests/wp3i_verify.py"
                        --host "$<TARGET_FILE:clearroll-host>"
                        --resources "${vulkan_resource_dir}"
                        --fixtures "${spk_wp3i_fixture_dir}"
                        --out "${CMAKE_CURRENT_BINARY_DIR}/wp3i-verify")
                    set_tests_properties(spk_wp3i_host_verify PROPERTIES
                        FIXTURES_REQUIRED spk_wp3i_fixtures
                        TIMEOUT 300
                        RESOURCE_LOCK spektralab_gpu
                        ENVIRONMENT "PYTHONIOENCODING=utf-8")
                    # Its HEAD-vs-current A/B needs a second host build, so that
                    # section stays a PM-level artifact (the script skips it when
                    # --head-* is absent).
                else()
                    # Explicit skip, never a silent pass: the fixtures generator
                    # and the runner are Python scripts.
                    foreach(spk_wp3i_test IN ITEMS spk_wp3i_fixtures spk_wp3i_math_verify)
                        add_test(NAME ${spk_wp3i_test} COMMAND "${CMAKE_COMMAND}" -E echo
                            "SKIPPED: Python3 interpreter not found; WP-3I verification needs engine/tests/wp3i_fixtures.py")
                        set_tests_properties(${spk_wp3i_test} PROPERTIES
                            SKIP_REGULAR_EXPRESSION "SKIPPED:")
                    endforeach()
                endif()
            endif()
        endif()

        if(SPEKTRALAB_BUILD_TEST_DLL)
            # Compile the same pipeline/core as the static engine. Export only
            # the public C boundary; callers never free DLL allocations themselves.
            set(shared_sources $<TARGET_OBJECTS:spektralab_pipeline> src/gpu/vulkan_gpu.cpp)
            if(WIN32)
                list(APPEND shared_sources windows_exports.def)
            endif()
            add_library(spektralab_engine_shared SHARED ${shared_sources})
            set_target_properties(spektralab_engine_shared PROPERTIES
                OUTPUT_NAME spektrafilm_engine PREFIX "")
            target_compile_features(spektralab_engine_shared PUBLIC cxx_std_20)
            target_compile_definitions(spektralab_engine_shared PRIVATE "$<$<CONFIG:Debug>:CLEARROLL_DEV_SHADER_RELOAD>")
            target_include_directories(spektralab_engine_shared PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/include"
                "${CMAKE_CURRENT_SOURCE_DIR}/src"
                "${CMAKE_CURRENT_SOURCE_DIR}/third_party/vma"
                "${vulkan_generated}")
            target_link_libraries(spektralab_engine_shared PRIVATE spektralab_core spk_volk)
            if(NOT WIN32)
                target_link_libraries(spektralab_engine_shared PRIVATE Threads::Threads)
            endif()
            add_dependencies(spektralab_engine_shared spektralab_vulkan_resources)
        endif()

        if(BUILD_TESTING)
            add_executable(spk_vulkan_smoke tests/gpu_vulkan_smoke.cpp)
            target_compile_definitions(spk_vulkan_smoke PRIVATE "$<$<CONFIG:Debug>:CLEARROLL_DEV_SHADER_RELOAD>")
            target_include_directories(spk_vulkan_smoke PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/include"
                "${CMAKE_CURRENT_SOURCE_DIR}/src")
            target_link_libraries(spk_vulkan_smoke PRIVATE spektralab_engine)
            add_dependencies(spk_vulkan_smoke spektralab_vulkan_resources)
            add_test(NAME spk_vulkan_smoke
                COMMAND spk_vulkan_smoke "${vulkan_resource_dir}")

            foreach(probe film_response stock_exposure grain pointwise resample transfer device_lost geometry lut_di view no_film bw scene_latitude overscan pair di_encode headroom mask fused_parity bayer_demosaic lens_correct blur_tiled hsl_mixer color_balance)
                add_executable(spk_vulkan_${probe} tests/gpu_vulkan_${probe}.cpp)
                target_include_directories(spk_vulkan_${probe} PRIVATE
                    "${CMAKE_CURRENT_SOURCE_DIR}/include"
                    "${CMAKE_CURRENT_SOURCE_DIR}/src")
                target_link_libraries(spk_vulkan_${probe} PRIVATE spektralab_engine)
                add_dependencies(spk_vulkan_${probe} spektralab_vulkan_resources)
                add_test(NAME spk_vulkan_${probe}
                    COMMAND spk_vulkan_${probe} "${vulkan_resource_dir}")
            endforeach()
                add_test(NAME spk_vulkan_transfer_1_0
                    COMMAND spk_vulkan_transfer "${vulkan_resource_dir}")
                set_tests_properties(spk_vulkan_transfer_1_0 PROPERTIES ENVIRONMENT "SPEKTRAFILM_VULKAN_API=1.0")
                # WP-3D: the mixer must behave the same on the Vulkan 1.0 tier,
                # whose SPIR-V comes from the GLSL emitter rather than slangc.
                add_test(NAME spk_vulkan_hsl_mixer_1_0
                    COMMAND spk_vulkan_hsl_mixer "${vulkan_resource_dir}")
                set_tests_properties(spk_vulkan_hsl_mixer_1_0 PROPERTIES ENVIRONMENT "SPEKTRAFILM_VULKAN_API=1.0")
                # WP-3D: the colour-balance balance has to move the same pixels
                # on the 1.0 tier. The probe compares both tiers inside one
                # process as well, so this entry pins the tier the numbers came
                # from.
                add_test(NAME spk_vulkan_color_balance_1_0
                    COMMAND spk_vulkan_color_balance "${vulkan_resource_dir}")
                set_tests_properties(spk_vulkan_color_balance_1_0 PROPERTIES ENVIRONMENT "SPEKTRAFILM_VULKAN_API=1.0")
                # WP-3E: the optical dodge/burn gate. Its source is
                # `tests/gpu_vulkan_dodge_burn.cpp` (the design's name for it),
                # and the registered test names carry the `optical_` prefix
                # because the frozen verify command filters on
                # `ctest -R optical_dodge_burn`. Pointwise kernel, one 1-D grid:
                # the Vulkan 1.0 tier must behave identically.
                add_executable(spk_vulkan_optical_dodge_burn tests/gpu_vulkan_dodge_burn.cpp)
                target_include_directories(spk_vulkan_optical_dodge_burn PRIVATE
                    "${CMAKE_CURRENT_SOURCE_DIR}/include"
                    "${CMAKE_CURRENT_SOURCE_DIR}/src")
                target_link_libraries(spk_vulkan_optical_dodge_burn PRIVATE spektralab_engine)
                add_dependencies(spk_vulkan_optical_dodge_burn spektralab_vulkan_resources)
                add_test(NAME spk_vulkan_optical_dodge_burn
                    COMMAND spk_vulkan_optical_dodge_burn "${vulkan_resource_dir}")
                add_test(NAME spk_vulkan_optical_dodge_burn_1_0
                    COMMAND spk_vulkan_optical_dodge_burn "${vulkan_resource_dir}")
                set_tests_properties(spk_vulkan_optical_dodge_burn_1_0 PROPERTIES ENVIRONMENT "SPEKTRAFILM_VULKAN_API=1.0")
                # WP-3E: the 4096-long-edge hard-edge stress (the harness
                # `tests/gpu_vulkan_dodge_burn_edgestress.cpp`). It is not in
                # the probe loop because its executable and test names differ
                # from the source's; it takes the same resource directory and
                # links the same archive as the gate above. Both API tiers: the
                # sampled edge width is a property of the kernel, not of the
                # loader.
                add_executable(spk_vulkan_optical_dodge_burn_edgestress
                    tests/gpu_vulkan_dodge_burn_edgestress.cpp)
                target_include_directories(spk_vulkan_optical_dodge_burn_edgestress PRIVATE
                    "${CMAKE_CURRENT_SOURCE_DIR}/include"
                    "${CMAKE_CURRENT_SOURCE_DIR}/src")
                target_link_libraries(spk_vulkan_optical_dodge_burn_edgestress PRIVATE spektralab_engine)
                add_dependencies(spk_vulkan_optical_dodge_burn_edgestress spektralab_vulkan_resources)
                add_test(NAME spk_vulkan_optical_dodge_burn_edgestress
                    COMMAND spk_vulkan_optical_dodge_burn_edgestress "${vulkan_resource_dir}")
                add_test(NAME spk_vulkan_optical_dodge_burn_edgestress_1_0
                    COMMAND spk_vulkan_optical_dodge_burn_edgestress "${vulkan_resource_dir}")
                set_tests_properties(spk_vulkan_optical_dodge_burn_edgestress_1_0 PROPERTIES ENVIRONMENT "SPEKTRAFILM_VULKAN_API=1.0")


            add_executable(spk_imprint_raster tests/imprint_raster.cpp)
            target_include_directories(spk_imprint_raster PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src")
            target_link_libraries(spk_imprint_raster PRIVATE spektralab_engine)
            add_test(NAME spk_imprint_raster COMMAND spk_imprint_raster)

            add_test(NAME spk_vulkan_scene_latitude_api
                COMMAND spk_vulkan_scene_latitude "${vulkan_resource_dir}" --api)

            add_test(NAME spk_vulkan_mask_api
                COMMAND spk_vulkan_mask "${vulkan_resource_dir}" --api)

            # The C ABI contract the host restarts on: spk_device_lost() reports
            # the latch, and the engine still tears down on the lost device.
            add_executable(spk_device_lost_api tests/device_lost_api.cpp)
            target_include_directories(spk_device_lost_api PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/include"
                "${CMAKE_CURRENT_SOURCE_DIR}/src"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests")
            target_link_libraries(spk_device_lost_api PRIVATE spektralab_engine)
            add_dependencies(spk_device_lost_api spektralab_vulkan_resources)
            add_test(NAME spk_device_lost_api
                COMMAND spk_device_lost_api "${vulkan_resource_dir}")
            set_tests_properties(spk_device_lost_api PROPERTIES SKIP_RETURN_CODE 77)

            # P0-3: the host's resident-editor budget -- the LRU policy plus
            # the suspend/resume contract it is built on.
            add_executable(spk_host_residency tests/host_residency.cpp)
            target_include_directories(spk_host_residency PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/include"
                "${CMAKE_CURRENT_SOURCE_DIR}/src"
                "${CMAKE_CURRENT_SOURCE_DIR}/host")
            target_link_libraries(spk_host_residency PRIVATE spektralab_engine)
            add_test(NAME spk_host_residency
                COMMAND spk_host_residency "${vulkan_resource_dir}")

            # P1-7: the parametric development model's parameter surface,
            # exact bypass, push direction and temperature equivalence.
            add_executable(spk_development_morph tests/development_morph.cpp)
            target_include_directories(spk_development_morph PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/include"
                "${CMAKE_CURRENT_SOURCE_DIR}/src")
            target_link_libraries(spk_development_morph PRIVATE spektralab_engine)
            add_test(NAME spk_development_morph
                COMMAND spk_development_morph "${vulkan_resource_dir}")

            # P1-8: the scan/viewing illuminants -- schema surface, the exact
            # empty bypass and the named-light refusal.
            add_executable(spk_illuminants tests/illuminants.cpp)
            target_include_directories(spk_illuminants PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/include"
                "${CMAKE_CURRENT_SOURCE_DIR}/src")
            target_link_libraries(spk_illuminants PRIVATE spektralab_engine)
            add_test(NAME spk_illuminants
                COMMAND spk_illuminants "${vulkan_resource_dir}")

            add_executable(spk_exposure_metering tests/exposure_metering.cpp)
            target_include_directories(spk_exposure_metering PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/include"
                "${CMAKE_CURRENT_SOURCE_DIR}/src")
            target_link_libraries(spk_exposure_metering PRIVATE spektralab_engine)
            add_test(NAME spk_exposure_metering
                COMMAND spk_exposure_metering "${vulkan_resource_dir}")

            # P1-12: the Dekker split-product fallback must keep working on
            # devices/drivers that cannot reproduce a fused multiply-add. The
            # test forces the fallback before engine creation.
            add_executable(spk_math_fallback tests/math_fallback.cpp)
            target_include_directories(spk_math_fallback PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/include"
                "${CMAKE_CURRENT_SOURCE_DIR}/src")
            target_link_libraries(spk_math_fallback PRIVATE spektralab_engine)
            add_test(NAME spk_math_fallback
                COMMAND spk_math_fallback "${vulkan_resource_dir}")

            add_executable(spk_vulkan_math_gate tests/gpu_vulkan_math_gate.cpp)
            target_include_directories(spk_vulkan_math_gate PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src")
            target_link_libraries(spk_vulkan_math_gate PRIVATE spektralab_engine)
            set(gate_root "${CMAKE_CURRENT_BINARY_DIR}/math-gate")
            set(gate_fixtures)
            foreach(kind unfused mixed broken missing)
                set(dir "${gate_root}/${kind}")
                set(mixed 0)
                if(kind STREQUAL "mixed")
                    set(mixed 1)
                endif()
                add_custom_command(OUTPUT "${dir}/spk_math_probe.spv"
                    COMMAND "${CMAKE_COMMAND}" -E make_directory "${dir}"
                    COMMAND "${SPEKTRALAB_GLSLANG}" -V --target-env vulkan1.0 -DPAIR=0 -DMIXED=${mixed}
                        -o "${dir}/spk_math_probe.spv" "${CMAKE_CURRENT_SOURCE_DIR}/tests/math_gate_fault.comp"
                    DEPENDS tests/math_gate_fault.comp VERBATIM)
                list(APPEND gate_fixtures "${dir}/spk_math_probe.spv")
                if(kind STREQUAL "broken")
                    add_custom_command(OUTPUT "${dir}/spk_split_probe.spv"
                        COMMAND "${SPEKTRALAB_GLSLANG}" -V --target-env vulkan1.0 -DPAIR=1 -DMIXED=0
                            -o "${dir}/spk_split_probe.spv" "${CMAKE_CURRENT_SOURCE_DIR}/tests/math_gate_fault.comp"
                        DEPENDS "${dir}/spk_math_probe.spv" tests/math_gate_fault.comp VERBATIM)
                    list(APPEND gate_fixtures "${dir}/spk_split_probe.spv")
                elseif(NOT kind STREQUAL "missing")
                    add_custom_command(OUTPUT "${dir}/spk_split_probe.spv"
                        COMMAND "${CMAKE_COMMAND}" -E copy "${vulkan_shader_dir}/spk_split_probe.spv" "${dir}/spk_split_probe.spv"
                        DEPENDS "${dir}/spk_math_probe.spv" "${vulkan_shader_dir}/spk_split_probe.spv" VERBATIM)
                    list(APPEND gate_fixtures "${dir}/spk_split_probe.spv")
                endif()
            endforeach()
            add_custom_target(spk_math_gate_fixtures DEPENDS ${gate_fixtures})
            add_dependencies(spk_vulkan_math_gate spk_math_gate_fixtures)
            foreach(kind unfused mixed broken missing)
                if(kind STREQUAL "broken" OR kind STREQUAL "missing")
                    set(expect fail)
                    set(message "split-product probe")
                else()
                    set(expect pass)
                    set(message "split product")
                endif()
                add_test(NAME spk_math_gate_${kind} COMMAND spk_vulkan_math_gate "${gate_root}/${kind}" ${expect} "${message}")
                set_tests_properties(spk_math_gate_${kind} PROPERTIES ENVIRONMENT "SPEKTRAFILM_VULKAN_FORCE_SPLIT=0;SPEKTRAFILM_VULKAN_STRICT_FMA=0")
            endforeach()
            add_test(NAME spk_math_gate_strict COMMAND spk_vulkan_math_gate "${gate_root}/unfused" fail "STRICT_FMA=1")
            set_tests_properties(spk_math_gate_strict PROPERTIES ENVIRONMENT "SPEKTRAFILM_VULKAN_FORCE_SPLIT=1;SPEKTRAFILM_VULKAN_STRICT_FMA=1")
            add_test(NAME spk_math_gate_forced COMMAND spk_vulkan_math_gate "${vulkan_shader_dir}" pass "forced split")
            set_tests_properties(spk_math_gate_forced PROPERTIES ENVIRONMENT "SPEKTRAFILM_VULKAN_FORCE_SPLIT=1;SPEKTRAFILM_VULKAN_STRICT_FMA=0")

            if(SPEKTRALAB_BUILD_TEST_DLL)
                add_executable(spk_windows_feature_boundaries tests/windows_feature_boundaries.cpp)
                target_compile_features(spk_windows_feature_boundaries PRIVATE cxx_std_20)
                target_include_directories(spk_windows_feature_boundaries PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
                target_link_libraries(spk_windows_feature_boundaries PRIVATE spektralab_engine_shared)
                add_test(NAME spk_windows_feature_boundaries
                    COMMAND spk_windows_feature_boundaries "${vulkan_resource_dir}")

                add_executable(spk_render_fixture tests/render_fixture.cpp)
                target_compile_features(spk_render_fixture PRIVATE cxx_std_20)
                target_include_directories(spk_render_fixture PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
                target_link_libraries(spk_render_fixture PRIVATE spektralab_engine_shared)
                file(MAKE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/fixtures")
                configure_file(tests/fixtures/windows/abi_probe.f32 fixtures/abi_probe.f32 COPYONLY)
                configure_file(tests/fixtures/windows/abi_probe_params.json fixtures/abi_probe_params.json COPYONLY)
                add_test(NAME spk_windows_c_abi
                    COMMAND spk_render_fixture "${vulkan_resource_dir}"
                        "${CMAKE_CURRENT_BINARY_DIR}/fixtures/abi_probe.f32" 3 2
                        "${CMAKE_CURRENT_BINARY_DIR}/fixtures/abi_probe_params.json"
                        "${CMAKE_CURRENT_BINARY_DIR}/fixtures/abi_probe.rgba16"
                        "${CMAKE_CURRENT_BINARY_DIR}/fixtures/abi_probe_report.json")

                find_package(Python3 QUIET COMPONENTS Interpreter)
                if(Python3_Interpreter_FOUND)
                    # The batch split must not change a pixel: one frame, three
                    # batch budgets, one output hash. See the driver docstring.
                    add_test(NAME spk_batch_boundary_parity
                        COMMAND "${Python3_EXECUTABLE}"
                            "${CMAKE_CURRENT_SOURCE_DIR}/tests/batch_boundary_parity.py"
                            "$<TARGET_FILE:spk_render_fixture>"
                            "${vulkan_resource_dir}"
                            "${CMAKE_CURRENT_BINARY_DIR}/fixtures/abi_probe_params.json")
                    set_tests_properties(spk_batch_boundary_parity PROPERTIES SKIP_RETURN_CODE 77)
                endif()
            endif()
        endif()
    else()
        if(SPEKTRALAB_REQUIRE_VULKAN)
            message(FATAL_ERROR "Vulkan headers (engine/setup-deps.sh) and glslangValidator are required for this build")
        endif()
        message(STATUS "Vulkan headers or glslangValidator missing; building portable core only")
    endif()
endif()
