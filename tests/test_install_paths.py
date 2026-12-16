"""--install-env 的两处路径问题：requirements 必须用绝对路径；install_adb 接受字符串目录。"""
import logging
import os
import tempfile
import unittest
from pathlib import Path

from environment_check import install_adb, install_packages

logger = logging.getLogger(__name__)


def recorder(code=0, out='', err=''):
    calls = {}

    def run(command, timeout=None):
        calls['command'] = command
        calls['timeout'] = timeout
        return code, out, err
    return run, calls


class InstallPathTests(unittest.TestCase):
    def test_pip_uses_absolute_requirements(self):
        # /* ===== 步骤1：pip 命令；数据源：假 runner；操作：1) requirements 是绝对路径且文件存在 ===== */
        logger.info('开始 pip 路径用例')
        run, calls = recorder()
        install_packages(runner=run)
        # 1.1 旧实现传相对路径 "requirements.txt"，从别的目录启动时 pip 找不到文件。
        target = Path(calls['command'][-1])
        self.assertTrue(target.is_absolute(), calls['command'])
        self.assertTrue(target.is_file(), target)
        self.assertEqual(target.name, 'requirements.txt')
        logger.info('pip 路径用例完成')

    def test_pip_frozen_refuses(self):
        # /* ===== 步骤2：安装包形态不跑 pip，给重装提示 ===== */
        logger.info('开始安装包形态用例')
        run, calls = recorder()
        ok, detail = install_packages(runner=run, frozen=True)
        self.assertFalse(ok)
        self.assertIn('安装程序', detail)
        self.assertNotIn('command', calls)
        logger.info('安装包形态用例完成')

    def test_install_adb_accepts_string_folder(self):
        # /* ===== 步骤3：install_adb 传字符串目录不应崩（旧实现 str / str 抛 TypeError） ===== */
        logger.info('开始字符串目录用例')
        run, _ = recorder()

        def failing_download(url, target):
            raise OSError('模拟下载失败')

        with tempfile.TemporaryDirectory() as folder:
            ok, detail = install_adb(runner=run, downloader=failing_download, folder=folder)
            self.assertFalse(ok)
            self.assertIn('下载或解压失败', detail)
            self.assertFalse((Path(folder) / 'platform-tools').exists() and
                             any((Path(folder) / 'platform-tools').iterdir()),
                             '下载失败不应留下半成品目录内容')
        logger.info('字符串目录用例完成')

    def test_pip_failure_message_is_short(self):
        # /* ===== 步骤4：pip 失败时只带最后一行，不甩整段输出 ===== */
        logger.info('开始 pip 失败用例')
        run, _ = recorder(code=1, err='line1\nline2\nERROR: no matching distribution')
        ok, detail = install_packages(runner=run)
        self.assertFalse(ok)
        self.assertIn('no matching distribution', detail)
        self.assertNotIn('line1', detail)
        logger.info('pip 失败用例完成')


if __name__ == '__main__':
    unittest.main()