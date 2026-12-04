"""Keep staged Lensfun calibration database + notice extraction verifiable offline."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ENGINE = Path(__file__).resolve().parents[1]
TOOLCHAIN = ENGINE / 'cmake/toolchain-mingw-w64.cmake'
spec = importlib.util.spec_from_file_location('lens_setup', ENGINE / 'setup-lens-codecs.py')
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class LensDependencyTests(unittest.TestCase):
    def test_stages_xml_database_and_notices_without_native_build(self):
        with tempfile.TemporaryDirectory(prefix='spk lens setup ') as temporary:
            root = Path(temporary)
            lens_src = root / 'fake-lensfun'
            (lens_src / 'data/db').mkdir(parents=True)
            (lens_src / 'data/db/slr-test.xml').write_text('<lensdatabase version="2"/>', encoding='utf-8')
            (lens_src / 'data/db/milc-test.xml').write_text('<lensdatabase version="2"/>', encoding='utf-8')
            (lens_src / 'COPYING').write_text('GPL', encoding='utf-8')
            (lens_src / 'COPYING.LESSER').write_text('LGPL', encoding='utf-8')
            (lens_src / 'data/COPYING.CC_BY-SA_3.0').write_text('CC-BY-SA', encoding='utf-8')
            (lens_src / 'README.md').write_text('Lensfun', encoding='utf-8')

            prefix = root / 'install'
            argv = [
                'setup-lens-codecs.py',
                '--sources', str(root / 'sources'),
                '--build', str(root / 'build'),
                '--install', str(prefix),
                '--toolchain', str(TOOLCHAIN),
                '--meson-cross-file', str(ENGINE / 'cmake/dummy.ini'),
            ]

            with mock.patch.object(sys, 'argv', argv), \
                 mock.patch.object(setup, 'sources', return_value=lens_src):
                setup.main()

            db_dir = prefix / 'share/lensfun/version_2'
            self.assertTrue((db_dir / 'slr-test.xml').is_file())
            self.assertTrue((db_dir / 'milc-test.xml').is_file())
            notices = prefix / 'share/spektralab-lens'
            for name in ('Lensfun-GPL.txt', 'Lensfun-LGPL.txt',
                         'Lensfun-database-CC-BY-SA-3.0.txt', 'Lensfun-README.txt',
                         'lens-codecs-pins.json', 'README.txt'):
                self.assertTrue((notices / name).is_file(), f'missing notice {name}')

    def test_rejects_empty_database(self):
        with tempfile.TemporaryDirectory(prefix='spk lens empty ') as temporary:
            root = Path(temporary)
            lens_src = root / 'empty-lensfun'
            (lens_src / 'data/db').mkdir(parents=True)
            argv = [
                'setup-lens-codecs.py',
                '--sources', str(root / 'sources'),
                '--build', str(root / 'build'),
                '--install', str(root / 'install'),
            ]
            with mock.patch.object(sys, 'argv', argv), \
                 mock.patch.object(setup, 'sources', return_value=lens_src):
                with self.assertRaises(RuntimeError):
                    setup.main()

    def test_toolchain_finds_headers_in_caller_target_prefix(self):
        cmake = setup.__dict__.get('SPEKTRALAB_CMAKE') or shutil.which('cmake')
        if not cmake:
            self.skipTest('CMake is required for the toolchain lookup regression')
        with tempfile.TemporaryDirectory(prefix='spk target lookup ') as temporary:
            root = Path(temporary)
            prefix = root / 'target'
            headers = prefix / 'include/dummy'
            headers.mkdir(parents=True)
            (headers / 'dummy.h').touch()
            script = root / 'lookup.cmake'
            script.write_text(f'''
set(CMAKE_C_COMPILER unused)
set(CMAKE_CXX_COMPILER unused)
set(CMAKE_RC_COMPILER unused)
set(CMAKE_FIND_ROOT_PATH "{prefix.as_posix()}")
include("{TOOLCHAIN.as_posix()}")
include("{TOOLCHAIN.as_posix()}")
find_path(DUMMY_HEADER dummy.h PATHS "{prefix.as_posix()}/include" PATH_SUFFIXES dummy)
if(NOT DUMMY_HEADER STREQUAL "{headers.as_posix()}")
  message(FATAL_ERROR "Staged target header was hidden: ${{DUMMY_HEADER}}")
endif()
list(LENGTH CMAKE_FIND_ROOT_PATH root_count)
if(NOT root_count EQUAL 2)
  message(FATAL_ERROR "Toolchain repeated or replaced dependency roots: ${{CMAKE_FIND_ROOT_PATH}}")
endif()
''', encoding='utf-8')
            result = subprocess.run([cmake, '-P', str(script)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
