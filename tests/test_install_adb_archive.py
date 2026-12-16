"""install_adb 只有在「这次的包里确实带 adb.exe」时才算安装成功。

旧实现直接 extractall 再检查 platform-tools/adb.exe 是否存在：如果目录里本来就有一份
可用的旧 adb，下载到的包即使没有 adb.exe，也会被判成「补齐成功」——用户以为更新了，
实际用的还是旧文件。
"""
import logging
import tempfile
import unittest
import zipfile
from pathlib import Path

from environment_check import install_adb

logger = logging.getLogger(__name__)


def runner_ok():
    return lambda command, timeout=None: (0, 'Android Debug Bridge version 1.0.41', '')


def download_without_adb(url, target):
    with zipfile.ZipFile(target, 'w') as package:
        package.writestr('platform-tools/source.properties', 'Revision=35.0.0')


def download_with_adb(url, target):
    with zipfile.ZipFile(target, 'w') as package:
        package.writestr('platform-tools/adb.exe', 'MZ new')


class InstallAdbArchiveTests(unittest.TestCase):
    def test_archive_without_adb_is_reported_as_failure(self):
        # /* ===== 步骤1：包内无 adb.exe，但目录里有旧 adb；操作：1) 必须报失败 ===== */
        logger.info('开始包内缺 adb 用例')
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'platform-tools'
            target.mkdir()
            (target / 'adb.exe').write_text('OLD', encoding='utf-8')
            ok, detail = install_adb(runner=runner_ok(), downloader=download_without_adb, folder=folder)
            # 1.1 旧实现因为「目录里已有 adb.exe」返回 ok=True。
            self.assertFalse(ok)
            self.assertIn('没有 adb.exe', detail)
            self.assertEqual((target / 'adb.exe').read_text(encoding='utf-8'), 'OLD')
        logger.info('包内缺 adb 用例完成')

    def test_archive_with_adb_succeeds(self):
        # /* ===== 步骤2：包内有 adb.exe 时正常安装 ===== */
        logger.info('开始包内带 adb 用例')
        with tempfile.TemporaryDirectory() as folder:
            ok, detail = install_adb(runner=runner_ok(), downloader=download_with_adb, folder=folder)
            self.assertTrue(ok, detail)
            self.assertTrue((Path(folder) / 'platform-tools' / 'adb.exe').is_file())
        logger.info('包内带 adb 用例完成')

    def test_unversioned_adb_is_rejected(self):
        # /* ===== 步骤3：包里有 adb.exe 但跑不起来时仍算失败 ===== */
        logger.info('开始 adb 跑不起来用例')
        with tempfile.TemporaryDirectory() as folder:
            ok, detail = install_adb(runner=lambda command, timeout=None: (1, '', 'boom'),
                                     downloader=download_with_adb, folder=folder)
            self.assertFalse(ok)
            self.assertIn('无法运行', detail)
        logger.info('adb 跑不起来用例完成')


if __name__ == '__main__':
    unittest.main()