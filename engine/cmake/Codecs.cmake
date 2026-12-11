# Export codecs are fetched/verified by setup-codecs, never by CMake. Keep
# upstream builds isolated: libjpeg-turbo does not support add_subdirectory.
include(ExternalProject)
set(SPEKTRALAB_CODECS_DIR "${SPEKTRALAB_DEPS_DIR}/export-codecs" CACHE PATH "Pinned export codec source directory")
foreach(pair "libjpeg-turbo-3.2.1/CMakeLists.txt" "libpng-1.6.59/CMakeLists.txt" "zlib-ng-2.3.3/CMakeLists.txt" "libwebp-1.6.0/CMakeLists.txt"
             "libavif-1.4.2/CMakeLists.txt" "libaom-3.15.3/CMakeLists.txt")
    if(NOT EXISTS "${SPEKTRALAB_CODECS_DIR}/${pair}")
        message(FATAL_ERROR "Export codecs missing: run engine/setup-codecs.ps1 or engine/setup-codecs.sh, then set SPEKTRALAB_CODECS_DIR")
    endif()
endforeach()
set(codec_prefix "${CMAKE_CURRENT_BINARY_DIR}/codec-install")
file(MAKE_DIRECTORY "${codec_prefix}/include")
set(codec_args -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=${codec_prefix}
    -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_C_COMPILER=${CMAKE_C_COMPILER}
    -DCMAKE_MAKE_PROGRAM=${CMAKE_MAKE_PROGRAM} -DCMAKE_POSITION_INDEPENDENT_CODE=ON)
if(CMAKE_TOOLCHAIN_FILE)
    list(APPEND codec_args -DCMAKE_TOOLCHAIN_FILE=${CMAKE_TOOLCHAIN_FILE})
endif()
if(MSVC)
    set(codec_jpeg "${codec_prefix}/lib/jpeg-static.lib")
    set(codec_png "${codec_prefix}/lib/libpng16_static.lib")
    set(codec_zlib "${codec_prefix}/lib/zlibstatic.lib")
    set(codec_webp "${codec_prefix}/lib/webp.lib")
    set(codec_webpmux "${codec_prefix}/lib/webpmux.lib")
    set(codec_sharpyuv "${codec_prefix}/lib/sharpyuv.lib")
else()
    set(codec_jpeg "${codec_prefix}/lib/libjpeg.a")
    set(codec_png "${codec_prefix}/lib/libpng16.a")
    set(codec_zlib "${codec_prefix}/lib/libz.a")
    set(codec_webp "${codec_prefix}/lib/libwebp.a")
    set(codec_webpmux "${codec_prefix}/lib/libwebpmux.a")
    set(codec_sharpyuv "${codec_prefix}/lib/libsharpyuv.a")
endif()
find_program(SPEKTRALAB_NASM nasm HINTS "${SPEKTRALAB_CODECS_DIR}/nasm-2.16.03")
set(jpeg_args -DENABLE_SHARED=OFF -DENABLE_STATIC=ON -DWITH_TURBOJPEG=OFF
    -DWITH_TOOLS=OFF -DWITH_TESTS=OFF -DWITH_SIMD=ON -DREQUIRE_SIMD=ON)
if(SPEKTRALAB_NASM)
    list(APPEND jpeg_args -DCMAKE_ASM_NASM_COMPILER=${SPEKTRALAB_NASM})
endif()
ExternalProject_Add(spk_jpeg_build SOURCE_DIR "${SPEKTRALAB_CODECS_DIR}/libjpeg-turbo-3.2.1"
    DOWNLOAD_COMMAND "" UPDATE_COMMAND "" CMAKE_ARGS ${codec_args} ${jpeg_args}
    BUILD_BYPRODUCTS "${codec_jpeg}" LOG_CONFIGURE ON LOG_BUILD ON LOG_INSTALL ON)
ExternalProject_Add(spk_zlib_build SOURCE_DIR "${SPEKTRALAB_CODECS_DIR}/zlib-ng-2.3.3"
    DOWNLOAD_COMMAND "" UPDATE_COMMAND "" CMAKE_ARGS ${codec_args}
        -DBUILD_SHARED_LIBS=OFF -DZLIB_COMPAT=ON -DBUILD_TESTING=OFF -DWITH_GTEST=OFF
    BUILD_BYPRODUCTS "${codec_zlib}" LOG_CONFIGURE ON LOG_BUILD ON LOG_INSTALL ON)
ExternalProject_Add(spk_png_build SOURCE_DIR "${SPEKTRALAB_CODECS_DIR}/libpng-1.6.59"
    DEPENDS spk_zlib_build DOWNLOAD_COMMAND "" UPDATE_COMMAND ""
    CMAKE_ARGS ${codec_args} -DPNG_SHARED=OFF -DPNG_STATIC=ON -DPNG_TESTS=OFF -DPNG_TOOLS=OFF
        -DZLIB_LIBRARY=${codec_zlib} -DZLIB_INCLUDE_DIR=${codec_prefix}/include
    BUILD_BYPRODUCTS "${codec_png}" LOG_CONFIGURE ON LOG_BUILD ON LOG_INSTALL ON)
ExternalProject_Add(spk_webp_build SOURCE_DIR "${SPEKTRALAB_CODECS_DIR}/libwebp-1.6.0"
    DOWNLOAD_COMMAND "" UPDATE_COMMAND "" CMAKE_ARGS ${codec_args}
        -DBUILD_SHARED_LIBS=OFF -DWEBP_BUILD_LIBWEBPMUX=ON -DWEBP_BUILD_ANIM_UTILS=OFF
        -DWEBP_BUILD_CWEBP=OFF -DWEBP_BUILD_DWEBP=OFF -DWEBP_BUILD_GIF2WEBP=OFF
        -DWEBP_BUILD_IMG2WEBP=OFF -DWEBP_BUILD_VWEBP=OFF -DWEBP_BUILD_WEBPINFO=OFF
        -DWEBP_BUILD_WEBPMUX=OFF -DWEBP_BUILD_EXTRAS=OFF -DWEBP_USE_THREAD=OFF
    BUILD_BYPRODUCTS "${codec_webp}" "${codec_webpmux}" "${codec_sharpyuv}" LOG_CONFIGURE ON LOG_BUILD ON LOG_INSTALL ON)
foreach(codec webp webpmux sharpyuv)
    add_library(spk_codec_${codec} STATIC IMPORTED GLOBAL)
    set_target_properties(spk_codec_${codec} PROPERTIES IMPORTED_LOCATION "${codec_${codec}}"
        INTERFACE_INCLUDE_DIRECTORIES "${codec_prefix}/include")
    add_dependencies(spk_codec_${codec} spk_webp_build)
endforeach()
set_property(TARGET spk_codec_webpmux PROPERTY INTERFACE_LINK_LIBRARIES spk_codec_webp)
set_property(TARGET spk_codec_webp PROPERTY INTERFACE_LINK_LIBRARIES spk_codec_sharpyuv)
set(codec_avif "${codec_prefix}/lib/${CMAKE_STATIC_LIBRARY_PREFIX}avif${CMAKE_STATIC_LIBRARY_SUFFIX}")
set(avif_args -DBUILD_SHARED_LIBS=OFF -DAVIF_CODEC_AOM=LOCAL -DAVIF_LIBYUV=OFF -DAVIF_LIBSHARPYUV=OFF
    -DAVIF_BUILD_TESTS=OFF -DAVIF_BUILD_APPS=OFF -DFETCHCONTENT_FULLY_DISCONNECTED=ON
    "-DFETCHCONTENT_SOURCE_DIR_LIBAOM=${SPEKTRALAB_CODECS_DIR}/libaom-3.15.3"
    -DCMAKE_CXX_COMPILER=${CMAKE_CXX_COMPILER})
if(SPEKTRALAB_NASM)
    list(APPEND avif_args -DCMAKE_ASM_NASM_COMPILER=${SPEKTRALAB_NASM})
endif()
# AOM generates its SIMD dispatch tables with Perl. Git for Windows also
# provides Perl in installations that do not put usr/bin on PATH.
if(WIN32)
    find_package(Git QUIET)
    if(GIT_FOUND)
        get_filename_component(git_bin "${GIT_EXECUTABLE}" DIRECTORY)
        find_program(SPEKTRALAB_PERL perl HINTS "${git_bin}/../usr/bin" "${git_bin}/../../usr/bin")
    endif()
    if(SPEKTRALAB_PERL)
        list(APPEND avif_args "-DPERL_EXECUTABLE=${SPEKTRALAB_PERL}")
    endif()
endif()
ExternalProject_Add(spk_avif_build SOURCE_DIR "${SPEKTRALAB_CODECS_DIR}/libavif-1.4.2"
    DOWNLOAD_COMMAND "" UPDATE_COMMAND "" CMAKE_ARGS ${codec_args} ${avif_args}
    INSTALL_COMMAND "${CMAKE_COMMAND}" --install <BINARY_DIR> --config $<CONFIG>
    BUILD_BYPRODUCTS "${codec_avif}" LOG_CONFIGURE ON LOG_BUILD ON LOG_INSTALL ON)
add_library(spk_codec_avif STATIC IMPORTED GLOBAL)
set_target_properties(spk_codec_avif PROPERTIES IMPORTED_LOCATION "${codec_avif}"
    INTERFACE_INCLUDE_DIRECTORIES "${codec_prefix}/include" INTERFACE_COMPILE_DEFINITIONS AVIF_USING_STATIC_LIBS)
add_dependencies(spk_codec_avif spk_avif_build)
find_package(Threads REQUIRED)
set_property(TARGET spk_codec_avif PROPERTY INTERFACE_LINK_LIBRARIES Threads::Threads)
if(UNIX)
    set_property(TARGET spk_codec_avif APPEND PROPERTY INTERFACE_LINK_LIBRARIES m)
endif()
foreach(codec jpeg png zlib)
    add_library(spk_codec_${codec} STATIC IMPORTED GLOBAL)
    set_target_properties(spk_codec_${codec} PROPERTIES IMPORTED_LOCATION "${codec_${codec}}"
        INTERFACE_INCLUDE_DIRECTORIES "${codec_prefix}/include")
    add_dependencies(spk_codec_${codec} spk_${codec}_build)
endforeach()
set_property(TARGET spk_codec_png PROPERTY INTERFACE_LINK_LIBRARIES spk_codec_zlib)
file(MAKE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/third-party/codecs")
foreach(notice "libjpeg-turbo-3.2.1/LICENSE.md" "libjpeg-turbo-3.2.1/README.ijg"
               "libpng-1.6.59/LICENSE" "zlib-ng-2.3.3/LICENSE.md"
               "libwebp-1.6.0/COPYING" "libwebp-1.6.0/PATENTS"
               "libavif-1.4.2/LICENSE" "libaom-3.15.3/LICENSE" "libaom-3.15.3/PATENTS"
               "libaom-3.15.3/third_party/libyuv/LICENSE" "libaom-3.15.3/third_party/x86inc/LICENSE"
               "libaom-3.15.3/third_party/fastfeat/LICENSE" "libaom-3.15.3/third_party/vector/LICENSE")
    string(REPLACE "/" "-" destination "${notice}")
    configure_file("${SPEKTRALAB_CODECS_DIR}/${notice}" "third-party/codecs/${destination}" COPYONLY)
endforeach()
