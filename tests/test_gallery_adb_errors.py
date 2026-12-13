"""图集截图/缓存读取：adb 起不来时要指出路径，超时要说清。"""
import logging
import unittest

from gallery_capture import read_gallery_screenshot

logger = logging.getLogger(__name__)


class FakeAdb:
    def __init__(self, executable):
        self.executable = executable
        self.serial = 'emulator-5554'


class GalleryAdbErrorTests(unittest.TestCase):
    def test_missing_adb_names_the_path(self):
        # /* ===== 步骤1：adb 不存在；数据源：假 Adb；操作：1) 提示含路径 ===== */
        logger.info('开始图集 adb 缺失测试')
        with self.assertRaises(RuntimeError) as caught:
            read_gallery_screenshot(FakeAdb('C:/no-such-adb-for-test.exe'))
        message = str(caught.exception)
        # 1.1 关键：不能出现 `[WinError 2]` 这种原文。
        self.assertIn('no-such-adb-for-test.exe', message)
        self.assertNotIn('WinError', message)
        self.assertNotIn('。。', message)
        logger.info('图集 adb 缺失测试完成')

    def test_directory_as_adb_is_readable(self):
        # /* ===== 步骤2：把目录当 adb；数据源：系统目录；操作：1) 同样报路径 ===== */
        logger.info('开始图集 adb 目录测试')
        with self.assertRaises(RuntimeError) as caught:
            read_gallery_screenshot(FakeAdb('C:/Windows'))
        self.assertIn('C:/Windows', str(caught.exception))
        self.assertNotIn('WinError', str(caught.exception))
        logger.info('图集 adb 目录测试完成')


if __name__ == '__main__':
    unittest.main()