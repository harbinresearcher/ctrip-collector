import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app
import workbench_server


class WorkbenchLauncherTests(unittest.TestCase):
    def test_app_passes_explicit_emulator_to_workbench(self):
        argv = ['app.py', '--workbench', '--output', 'data', '--adb', 'adb.exe',
                '--adb-serial', 'emulator-5556', '--port', '0']
        with patch('sys.argv', argv), patch.object(workbench_server, 'serve_workbench', create=True) as serve:
            app.main()
        serve.assert_called_once_with(Path('data'), 'adb.exe', 0, adb_serial='emulator-5556', open_browser=True)

    def test_app_can_launch_workbench_without_adb(self):
        with (patch('sys.argv', ['app.py', '--workbench', '--no-browser']),
              patch.object(app, 'HOME', Path('missing-app-folder')),
              patch('app.shutil.which', return_value=None),
              patch.dict('os.environ', {'ANDROID_HOME': '', 'ANDROID_SDK_ROOT': '', 'LOCALAPPDATA': ''}),
              patch.object(workbench_server, 'serve_workbench', create=True) as serve):
            app.main()
        serve.assert_called_once_with(Path('missing-app-folder/data'), None, 8765,
                                      adb_serial=None, open_browser=False)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows 的默认 Android SDK 目录')
    def test_installed_workbench_finds_default_windows_sdk_without_path(self):
        with tempfile.TemporaryDirectory() as folder:
            local_app_data = Path(folder)
            adb = local_app_data / 'Android' / 'Sdk' / 'platform-tools' / 'adb.exe'
            adb.parent.mkdir(parents=True)
            adb.touch()
            output = local_app_data / 'CtripCollector' / 'data'
            argv = ['CtripCollector.exe', '--workbench', '--output', str(output)]
            with (patch('sys.argv', argv),
                  patch.object(app, 'HOME', local_app_data / 'Programs' / 'CtripCollector'),
                  patch('app.shutil.which', return_value=None),
                  patch.dict('os.environ', {'ANDROID_HOME': '', 'ANDROID_SDK_ROOT': '',
                                            'LOCALAPPDATA': str(local_app_data)}),
                  patch.object(workbench_server, 'serve_workbench') as serve):
                app.main()
            serve.assert_called_once_with(output, str(adb), 8765, adb_serial=None, open_browser=True)

    def test_workbench_finds_custom_sdk_without_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            sdk = root / 'custom sdk'
            adb = sdk / 'platform-tools' / ('adb.exe' if sys.platform == 'win32' else 'adb')
            adb.parent.mkdir(parents=True)
            adb.touch()
            with (patch('sys.argv', ['app.py', '--workbench']),
                  patch.object(app, 'HOME', root / 'app'),
                  patch('app.shutil.which', return_value=None),
                  patch.dict('os.environ', {'ANDROID_HOME': str(sdk)}),
                  patch.object(workbench_server, 'serve_workbench') as serve):
                app.main()
            serve.assert_called_once_with(root / 'app' / 'data', str(adb), 8765,
                                          adb_serial=None, open_browser=True)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows packaged ADB')
    def test_frozen_launcher_falls_back_to_its_bundled_adb(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bundled = root / '_internal' / 'adbutils' / 'binaries' / 'adb.exe'
            bundled.parent.mkdir(parents=True)
            bundled.touch()
            argv = ['CtripCollector.exe', '--workbench', '--no-browser']
            with (patch('sys.argv', argv),
                  patch.object(app, 'HOME', root),
                  patch.object(sys, 'frozen', True, create=True),
                  patch.object(sys, '_MEIPASS', str(root / '_internal'), create=True),
                  patch('app.shutil.which', return_value=None),
                  patch.dict('os.environ', {'ANDROID_HOME': '', 'ANDROID_SDK_ROOT': '', 'LOCALAPPDATA': ''}),
                  patch.object(workbench_server, 'serve_workbench') as serve):
                app.main()
            serve.assert_called_once_with(root / 'data', str(bundled), 8765,
                                          adb_serial=None, open_browser=False)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows packaged ADB')
    def test_frozen_launcher_prefers_the_installed_sdk(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bundled = root / '_internal' / 'adbutils' / 'binaries' / 'adb.exe'
            installed = root / 'sdk' / 'platform-tools' / 'adb.exe'
            for executable in (bundled, installed):
                executable.parent.mkdir(parents=True)
                executable.touch()
            with (patch.object(app, 'HOME', root),
                  patch.object(sys, 'frozen', True, create=True),
                  patch.object(sys, '_MEIPASS', str(root / '_internal'), create=True),
                  patch('app.shutil.which', return_value=None),
                  patch.dict('os.environ', {'ANDROID_HOME': str(root / 'sdk'), 'ANDROID_SDK_ROOT': ''})):
                self.assertEqual(app.default_adb(), str(installed))

    def test_workbench_starts_browser_and_closes_resources_after_interrupt(self):
        server = Mock(server_port=32100)
        server.serve_forever.side_effect = KeyboardInterrupt
        with (patch.object(workbench_server, 'create_server', return_value=server),
              patch('webbrowser.open', return_value=True) as browser,
              patch('sys.stdout', new_callable=io.StringIO) as stdout):
            workbench_server.serve_workbench(Path('data'), port=0, open_browser=True)
        self.assertIn('http://127.0.0.1:32100', stdout.getvalue())
        browser.assert_called_once_with('http://127.0.0.1:32100', new=2)
        server.manager.close.assert_called_once_with()
        server.server_close.assert_called_once_with()
