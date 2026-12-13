"""adb 输出不像 adb 时，提示要指出实际用的可执行文件。"""
import logging
import os
import tempfile
import unittest
from pathlib import Path

from runner import Adb, AndroidReadinessError

logger = logging.getLogger(__name__)


class AdbDeviceListTests(unittest.TestCase):
    def test_not_adb_names_the_executable(self):
        # /* ===== 步骤1：--adb 指到一个不输出设备列表的程序；数据源：临时 .cmd；操作：1) 提示含路径 ===== */
        logger.info('开始非 adb 可执行文件测试')
        if os.name != 'nt':
            self.skipTest('只在 Windows 上构造 .cmd')
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'fake-adb.cmd'
            fake.write_text('@echo off\r\necho not adb\r\n', encoding='ascii')
            adb = Adb(str(fake))
            with self.assertRaises(AndroidReadinessError) as caught:
                adb.connect()
            message = str(caught.exception)
            # 1.1 关键：只说「请重试」的话，指错文件的用户会一直重试。
            self.assertIn('fake-adb.cmd', message)
            self.assertIn('--adb', message)
            self.assertEqual(caught.exception.state, 'check_failed')
        logger.info('非 adb 可执行文件测试完成')


if __name__ == '__main__':
    unittest.main()