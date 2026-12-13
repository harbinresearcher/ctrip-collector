import http.client
import json
import os
from contextlib import closing
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from workbench_server import create_server


class EmulatorReadinessTests(unittest.TestCase):
    def check(self, *, replies=(), emulator=True, sdk=False, origin=None, pending=False):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            binary = root / 'private-sdk' / 'emulator' / 'emulator.exe'
            if emulator:
                binary.parent.mkdir(parents=True)
                binary.touch()
            with (patch.dict(os.environ, {
                    'CTRIP_EMULATOR_PATH': '' if sdk else str(binary), 'LOCALAPPDATA': str(root),
                    'ANDROID_HOME': '', 'ANDROID_SDK_ROOT': str(binary.parents[1]) if sdk else '', 'PATH': '',
                }), patch('android_tools.windows_restart_pending', return_value=pending),
                  patch('subprocess.run', side_effect=replies) as run, create_server(root, port=0) as server):
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    with closing(http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)) as conn:
                        conn.request('GET', '/api/emulator-readiness', headers={'Origin': origin} if origin else {})
                        response = conn.getresponse()
                        result = response.status, json.loads(response.read())
                finally:
                    server.shutdown()
                    thread.join(timeout=2)
                return result, [call.args[0] for call in run.call_args_list], binary

    @unittest.skipUnless(os.name == 'nt', 'Windows emulator diagnostics')
    def test_restart_hint_only_when_acceleration_failed(self):
        for code, expected in [(6, 'acceleration_restart_pending'), (0, 'ready')]:
            with self.subTest(code=code):
                actual, commands, _ = self.check(pending=True, replies=[
                    self.result(code, f'accel:\n{code}\nPrivate message\naccel\n'),
                    self.result(0, 'Private_Avd\n'),
                ])
                self.assertEqual(actual, (200, {'state': expected, 'profiles': 1}))
                self.assertEqual(len(commands), 2)

    @staticmethod
    def result(code, stdout, stderr=''):
        return subprocess.CompletedProcess([], code, stdout, stderr)

    @unittest.skipUnless(os.name == 'nt', 'Windows emulator diagnostics')
    def test_hardware_failure_keeps_profile_count_and_hides_raw_output(self):
        actual, commands, binary = self.check(replies=[
            self.result(6, 'accel:\r\n6\r\nPrivate driver message\r\naccel\r\n'),
            self.result(0, 'Private_Avd\r\nTravel_API_35\r\nPrivate_Avd\r\n'),
        ])
        self.assertEqual(actual, (200, {'state': 'acceleration_unavailable', 'profiles': 2}))
        self.assertEqual(commands, [[str(binary), '-accel-check'], [str(binary), '-list-avds']])

    @unittest.skipUnless(os.name == 'nt', 'Windows emulator diagnostics')
    def test_ready_missing_profiles_and_unknown_diagnostics_are_distinct(self):
        healthy = self.result(0, 'accel:\n0\nInstalled and usable\naccel\n')
        for replies, expected in (
            ([healthy, self.result(0, 'Travel_API_35\n')], {'state': 'ready', 'profiles': 1}),
            ([healthy, self.result(0, '')], {'state': 'no_profile', 'profiles': 0}),
            ([healthy, self.result(1, '', 'Settings unavailable')], {'state': 'check_failed', 'profiles': None}),
            ([subprocess.TimeoutExpired('emulator', 4), self.result(0, 'Travel_API_35\n')],
             {'state': 'check_failed', 'profiles': 1}),
            ([self.result(8, '', 'Executable failure'), self.result(0, '')],
             {'state': 'check_failed', 'profiles': 0}),
        ):
            with self.subTest(expected=expected):
                actual, _, _ = self.check(replies=replies)
                self.assertEqual(actual, (200, expected))

    @unittest.skipUnless(os.name == 'nt', 'Windows emulator diagnostics')
    def test_finds_official_emulator_in_configured_sdk(self):
        actual, commands, binary = self.check(sdk=True, replies=[
            self.result(0, 'accel:\n0\nInstalled and usable\naccel\n'),
            self.result(0, 'Travel_API_35\n'),
        ])
        self.assertEqual(actual, (200, {'state': 'ready', 'profiles': 1}))
        self.assertEqual(commands[0], [str(binary), '-accel-check'])

    def test_missing_or_unsupported_never_runs_a_command(self):
        actual, commands, _ = self.check(emulator=False)
        self.assertEqual(actual, (200, {'state': 'missing' if os.name == 'nt' else 'unsupported', 'profiles': None}))
        self.assertEqual(commands, [])

    def test_foreign_origin_never_runs_a_command(self):
        actual, commands, _ = self.check(origin='https://example.com')
        self.assertEqual(actual[0], 403)
        self.assertEqual(commands, [])
