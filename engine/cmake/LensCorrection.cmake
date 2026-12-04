set(SPEKTRALAB_LENS_PREFIX "${SPEKTRALAB_DEPS_DIR}/lens-codecs/install" CACHE PATH "Pinned Lensfun XML database installation")
if(NOT EXISTS "${SPEKTRALAB_LENS_PREFIX}/share/lensfun/version_2")
    message(FATAL_ERROR "Lens calibration database missing: run engine/setup-lens-codecs.py and set SPEKTRALAB_LENS_PREFIX")
endif()
# Lens matching, XML parsing, and geometric/vignetting math are compiled directly
# in engine/host/lens_db.cpp without external Lensfun/GLib static archives.
add_library(spk_lens INTERFACE)
# Keep lens calibration data beside the same resources as the material model.
# It is never loaded from an uncontrolled per-user/global installation.
file(COPY "${SPEKTRALAB_LENS_PREFIX}/share/lensfun/version_2" DESTINATION "${CMAKE_CURRENT_BINARY_DIR}/../resources/lensfun")
if(EXISTS "${SPEKTRALAB_LENS_PREFIX}/share/spektralab-lens")
    file(COPY "${SPEKTRALAB_LENS_PREFIX}/share/spektralab-lens/" DESTINATION "${CMAKE_CURRENT_BINARY_DIR}/third-party/lens")
endif()
