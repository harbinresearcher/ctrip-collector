import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from local_locks import FileLockBusy, reserve_android_device


BUSY_EXIT_CODE = 47
WORKER = """
import sys
from pathlib import Path
from time import sleep
from local_locks import FileLockBusy, reserve_android_device

try:
    with reserve_android_device(sys.argv[1]):
        if len(sys.argv) > 2:
            Path(sys.argv[2]).touch()
            sleep(180)
except FileLockBusy:
    sys.exit(47)
"""


class AndroidDeviceLeaseTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        environment = patch.dict(os.environ, {'LOCALAPPDATA': str(self.state)})
        environment.start()
        self.addCleanup(environment.stop)
        self.repo = Path(__file__).resolve().parent.parent

    def probe(self, serial, *, env=None):
        return subprocess.run([sys.executable, '-c', WORKER, serial], cwd=self.repo,
                              env=env, capture_output=True, timeout=10)

    def test_same_serial_excludes_a_second_process_without_blocking_other_serials(self):
        target = f'test-{uuid4().hex}:5555'
        with reserve_android_device(target):
            same = self.probe(target)
            other = self.probe(f'test-{uuid4().hex}')
            self.assertEqual(same.returncode, BUSY_EXIT_CODE, same.stderr)
            self.assertEqual(other.returncode, 0, other.stderr)
        released = self.probe(target)
        self.assertEqual(released.returncode, 0, released.stderr)

    @unittest.skipUnless(os.name == 'nt', 'Windows only')
    def test_windows_workers_share_the_lock_with_an_unusable_state_directory(self):
        target = f'test-{uuid4().hex}'
        blocked = self.state / 'not-a-directory'
        blocked.write_text('cannot create a lock directory here', encoding='utf-8')
        restricted_env = dict(os.environ, LOCALAPPDATA=str(blocked))
        with reserve_android_device(target):
            busy = self.probe(target, env=restricted_env)
            self.assertEqual(busy.returncode, BUSY_EXIT_CODE, busy.stderr)
        available = self.probe(target, env=restricted_env)
        self.assertEqual(available.returncode, 0, available.stderr)
        self.assertEqual(list(self.state.rglob('*.lock')), [])

    def test_abrupt_exit_releases_device_lock(self):
        target = f'test-{uuid4().hex}'
        ready = self.state / 'worker-ready'
        command = [sys.executable, '-c', WORKER, target, str(ready)]
        worker = subprocess.Popen(command, cwd=self.repo, stderr=subprocess.PIPE)
        try:
            deadline = monotonic() + 10
            while not ready.is_file() and worker.poll() is None and monotonic() < deadline:
                sleep(0.02)
            self.assertTrue(ready.is_file(), '子进程未获取设备占用锁')
            with self.assertRaises(FileLockBusy), reserve_android_device(target):
                self.fail('另一进程持锁时不应进入设备任务')
        finally:
            if worker.poll() is None:
                worker.kill()
            worker.communicate(timeout=10)

        paths = list(self.state.rglob('*.lock'))
        self.assertEqual(len(paths), 0 if os.name == 'nt' else 1)
        with reserve_android_device(target):
            self.assertEqual(list(self.state.rglob('*.lock')), paths)
