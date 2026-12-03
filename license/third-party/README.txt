Third-party licence texts for the binaries the installer ships
===============================================================

These are the verbatim licence files of the libraries statically linked into
spektralab-host.exe, copied from the exact source archives the engine build pins
(engine/cmake/input-codecs-pins.json and engine/cmake/lens-codecs-pins.json).
The engine's own build installs the same files under
share/spektralab-input-codecs/licenses and share/spektralab-lens; this directory
exists so that a Windows package built from a staged host can still carry them.

codecs (decode-only, statically linked)
  libheif-1.23.6-COPYING.txt            libheif 1.23.6, LGPL-3.0 (MIT for samples)
  libde265-1.1.3-COPYING.txt            libde265 1.1.3, LGPL-3.0 / MIT
  libde265-1.1.3-libde265-COPYING.txt   the LGPL-3.0 text libheif/libde265 rely on
  openexr-3.5.2-LICENSE.md              OpenEXR 3.5.2, BSD-3-Clause
  openexr-3.5.2-PATENTS.txt             OpenEXR patent grant
  openexr-3.5.2-external-deflate-COPYING.txt   libdeflate, MIT
  openexr-3.5.2-external-OpenJPH-LICENSE.txt   OpenJPH, BSD-2-Clause
  openexr-3.5.2-external-zstd-LICENSE.txt      zstd, BSD-3-Clause
  Imath-3.2.3-LICENSE.md                Imath 3.2.3, BSD-3-Clause
  Little-CMS-lcms2.19.1-LICENSE.txt     Little CMS 2.19.1, MIT

lens correction (Lensfun + GLib, statically linked)
  Lensfun-GPL-3.0.txt / Lensfun-LGPL-3.0.txt   Lensfun, LGPL-3.0-or-later
  Lensfun-database-CC-BY-SA-3.0.txt            the lens calibration database
  GLib-*.txt                                   GLib 2.86.5 REUSE licence set
  libffi-LICENSE.txt, proxy-libintl-COPYING.txt, PCRE2-LICENCE.txt,
  zlib-LICENSE.txt                             GLib's bundled dependencies

Microsoft Visual C++ runtime
  Microsoft-Runtime-NOTICE.txt          msvcp140*.dll, vcruntime140*.dll and
                                        WebView2Loader.dll are Microsoft
                                        redistributables, not open-source code.

Every text here is unmodified. The versions match the pins in engine/cmake/.
