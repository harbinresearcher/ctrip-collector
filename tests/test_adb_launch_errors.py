"""adb 路径不对时要说清是哪个路径，不能回 WinError 原文。"""
import logging
import unittest
from pathlib import Path

from runner import Adb

logger = logging.getLogger(__name__)


class AdbLaunchErrorTests(unittest.TestCase):
    def test_missing_executable_names_the_path(self):
        # /* ===== 步骤1：adb 路径不存在；数据源：临时目录；操作：1) 提示含路径与改法 ===== */
        logger.info('开始 adb 缺失路径测试')
        with self.assertRaises(RuntimeError) as caught:
            Adb(str(Path('C:/no-such-adb-for-test.exe'))).run('devices')
        message = str(caught.exception)
        # 1.1 关键：不能只有 `[WinError 2] 系统找不到指定的文件。`。
        self.assertIn('no-such-adb-for-test.exe', message)
        self.assertIn('--adb', message)
        self.assertNotIn('WinError', message)
        self.assertNotIn('。。', message)
        logger.info('adb 缺失路径测试完成')

    def test_directory_as_executable_is_readable(self):
        # /* ===== 步骤2：把目录当 adb；数据源：系统目录；操作：1) 同样给出路径 ===== */
        logger.info('开始 adb 目录测试')
        with self.assertRaises(RuntimeError) as caught:
            Adb('C:/Windows').run('devices')
        message = str(caught.exception)
        self.assertIn('C:/Windows', message)
        self.assertNotIn('WinError', message)
        logger.info('adb 目录测试完成')


if __name__ == '__main__':
    unittest.main()