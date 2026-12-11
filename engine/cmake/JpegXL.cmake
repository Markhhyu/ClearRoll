# Copy the verified libjxl tree and its pinned submodule sources into an
# isolated source directory. The codec source cache stays independently verifiable.
foreach(jxl_source libjxl-0.13.0 brotli-1.2.1 highway-1.2.0)
    if(NOT EXISTS "${SPEKTRALAB_CODECS_DIR}/${jxl_source}/CMakeLists.txt")
        message(FATAL_ERROR "JPEG XL sources missing; run engine/setup-codecs.ps1 or engine/setup-codecs.sh")
    endif()
endforeach()

foreach(codec jxl jxl_cms brotlienc brotlidec brotlicommon hwy)
    set(jxl_${codec} "${codec_prefix}/lib/${CMAKE_STATIC_LIBRARY_PREFIX}${codec}${CMAKE_STATIC_LIBRARY_SUFFIX}")
    list(APPEND jxl_byproducts "${jxl_${codec}}")
endforeach()
get_target_property(jxl_lcms spk_input_lcms IMPORTED_LOCATION)
if(MINGW AND CMAKE_CXX_COMPILER_ID STREQUAL "GNU" AND CMAKE_SYSTEM_PROCESSOR MATCHES "^(AMD64|amd64|x86_64|i.86)$")
    # Match the engine's MinGW stack-alignment workaround (GCC PR54412).
    # Highway's dynamic AVX2 decoder can spill YMM registers to 16-byte slots.
    set(jxl_cpu_flags "-DCMAKE_CXX_FLAGS=${CMAKE_CXX_FLAGS} -msse4.2 -DHWY_COMPILE_ONLY_STATIC")
endif()
ExternalProject_Add(spk_jxl_build SOURCE_DIR "${CMAKE_CURRENT_BINARY_DIR}/jxl-source"
    DOWNLOAD_COMMAND "${CMAKE_COMMAND}" -E copy_directory "${SPEKTRALAB_CODECS_DIR}/libjxl-0.13.0" <SOURCE_DIR>
        COMMAND "${CMAKE_COMMAND}" -E copy_directory "${SPEKTRALAB_CODECS_DIR}/brotli-1.2.1" <SOURCE_DIR>/third_party/brotli
        COMMAND "${CMAKE_COMMAND}" -E copy_directory "${SPEKTRALAB_CODECS_DIR}/highway-1.2.0" <SOURCE_DIR>/third_party/highway
    UPDATE_COMMAND ""
    CMAKE_ARGS ${codec_args} ${jxl_cpu_flags} -DCMAKE_CXX_COMPILER=${CMAKE_CXX_COMPILER}
        -DBUILD_SHARED_LIBS=OFF -DBUILD_TESTING=OFF
        -DJPEGXL_ENABLE_TOOLS=OFF -DJPEGXL_ENABLE_EXAMPLES=OFF -DJPEGXL_ENABLE_BENCHMARK=OFF
        -DJPEGXL_ENABLE_MANPAGES=OFF -DJPEGXL_ENABLE_DOXYGEN=OFF -DJPEGXL_ENABLE_OPENEXR=OFF
        -DJPEGXL_ENABLE_SJPEG=OFF -DJPEGXL_ENABLE_SKCMS=OFF -DJPEGXL_ENABLE_JNI=OFF
        -DJPEGXL_ENABLE_TRANSCODE_JPEG=OFF -DJPEGXL_ENABLE_FUZZERS=OFF -DJPEGXL_ENABLE_TCMALLOC=OFF
        "-DLCMS2_LIBRARY=${jxl_lcms}" "-DLCMS2_INCLUDE_DIR=${SPEKTRALAB_INPUT_CODEC_PREFIX}/include"
    # Declare the installed archives as products of the command that writes
    # them so Ninja relinks the host on dependency updates in the same build.
    BUILD_COMMAND "${CMAKE_COMMAND}" --build <BINARY_DIR> --config $<CONFIG>
        COMMAND "${CMAKE_COMMAND}" --install <BINARY_DIR> --config $<CONFIG>
    INSTALL_COMMAND ""
    BUILD_BYPRODUCTS ${jxl_byproducts} LOG_CONFIGURE ON LOG_BUILD ON LOG_INSTALL ON)

add_library(spk_codec_jxl STATIC IMPORTED GLOBAL)
set_target_properties(spk_codec_jxl PROPERTIES IMPORTED_LOCATION "${jxl_jxl}"
    INTERFACE_INCLUDE_DIRECTORIES "${codec_prefix}/include" INTERFACE_COMPILE_DEFINITIONS JXL_STATIC_DEFINE
    INTERFACE_LINK_LIBRARIES "${jxl_jxl_cms};${jxl_brotlienc};${jxl_brotlidec};${jxl_brotlicommon};${jxl_hwy};spk_input_lcms;Threads::Threads")
add_dependencies(spk_codec_jxl spk_jxl_build)
if(UNIX)
    set_property(TARGET spk_codec_jxl APPEND PROPERTY INTERFACE_LINK_LIBRARIES m)
endif()

foreach(notice "libjxl-0.13.0/LICENSE" "libjxl-0.13.0/PATENTS" "brotli-1.2.1/LICENSE" "highway-1.2.0/LICENSE")
    string(REPLACE "/" "-" destination "${notice}")
    configure_file("${SPEKTRALAB_CODECS_DIR}/${notice}" "third-party/codecs/${destination}" COPYONLY)
endforeach()
