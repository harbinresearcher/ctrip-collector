"""首次使用环境自检与一键补齐：检查只读、补齐只动缺失项。"""
import logging
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import environment_check as env
from environment_check import check_environment, describe, install_missing

logger = logging.getLogger(__name__)


class FakeRunner:
    """按命令内容返回预设结果，并记录调用。"""

    def __init__(self, mapping=None, default=(0, '', '')):
        self.mapping = mapping or {}
        self.default = default
        self.calls = []

    def __call__(self, command, timeout=25):
        self.calls.append(list(command))
        text = ' '.join(str(part) for part in command)
        for needle, result in self.mapping.items():
            if needle in text:
                return result
        return self.default


def make_zip(path, member='platform-tools/adb.exe', payload=b'MZ fake adb'):
    with zipfile.ZipFile(path, 'w') as package:
        package.writestr(member, payload)


class CheckEnvironmentTests(unittest.TestCase):
    def test_reports_ready_when_nothing_required_is_missing(self):
        # /* ===== 步骤1：全部就绪；数据源：可控的 adb 与输出目录；操作：1) ready 为真 ===== */
        logger.info('开始环境就绪用例')
        runner = FakeRunner({'version': (0, 'Android Debug Bridge version 1.0.41\n', ''),
                             'devices': (0, 'List of devices attached\n', '')})
        with tempfile.TemporaryDirectory() as tmp:
            adb = Path(tmp) / 'adb.exe'
            adb.write_bytes(b'MZ')
            with patch.object(env, 'probe_packages', lambda: env.entry('packages', '运行库', True, 'ok', '齐了')), \
                 patch.object(env, 'probe_browser', lambda runner=None: env.entry('browser', '浏览器', False, 'ok', 'Edge')), \
                 patch.object(env, 'probe_ocr', lambda runner=None: env.entry('ocr', '截图文字识别', False, 'ok', '中文')):
                report = check_environment(tmp, adapter=str(adb), runner=runner)
        self.assertTrue(report['ready'])
        self.assertEqual(report['missing'], [])
        self.assertEqual(len(report['checks']), 7)
        logger.info('环境就绪用例完成')

    def test_missing_adb_is_required_and_fixable(self):
        # /* ===== 步骤2：没有 adb；数据源：同构造；操作：1) 标记缺失且可自动安装 ===== */
        logger.info('开始缺少 ADB 用例')
        runner = FakeRunner({'version': (1, '', 'not found')}, default=(1, '', 'missing'))
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(env, 'local_app_folder', lambda: Path(tmp) / 'appdata'), \
             patch('environment_check.shutil.which', return_value=None):
            report = check_environment(tmp, runner=runner)
        adb = next(item for item in report['checks'] if item['id'] == 'adb')
        self.assertEqual(adb['state'], 'missing')
        self.assertEqual(adb['fix'], 'adb')
        self.assertIn('adb', report['fixable'])
        logger.info('缺少 ADB 用例完成')

    def test_unwritable_output_is_reported(self):
        # /* ===== 步骤3：输出目录不可写；数据源：把目录伪装成文件；操作：1) 报缺失 ===== */
        logger.info('开始输出目录不可写用例')
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / 'blocked'
            blocker.write_text('x', encoding='utf-8')
            item = env.probe_output(blocker / 'sub')
        self.assertEqual(item['state'], 'missing')
        self.assertEqual(item['id'], 'output')
        logger.info('输出目录不可写用例完成')


class InstallTests(unittest.TestCase):
    def test_installs_adb_from_archive(self):
        # /* ===== 步骤1：补齐 ADB；数据源：假下载 + 假 zip；操作：1) 解压到本地目录并验证 ===== */
        logger.info('开始 ADB 补齐用例')
        runner = FakeRunner({'version': (0, 'Android Debug Bridge version 1.0.41\n', '')})
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'platform-tools.zip'
            make_zip(archive)

            def download(url, target):
                Path(target).write_bytes(archive.read_bytes())

            report = {'checks': [env.entry('adb', 'ADB', True, 'missing', '没有', 'adb')]}
            results = install_missing(report, tmp, runner=runner, downloader=download,
                                      target_folder=Path(tmp))
            self.assertTrue(results[0]['ok'], results)
            self.assertTrue((Path(tmp) / 'platform-tools' / 'adb.exe').is_file())
        logger.info('ADB 补齐用例完成')

    def test_frozen_build_refuses_pip(self):
        # /* ===== 步骤2：安装包形态不自动 pip；数据源：同构造；操作：1) 给出可读原因 ===== */
        logger.info('开始安装包形态用例')
        report = {'checks': [env.entry('packages', '运行库', True, 'missing', '缺 PySide6', 'pip')]}
        results = install_missing(report, '.', runner=FakeRunner(), frozen=True)
        self.assertFalse(results[0]['ok'])
        self.assertIn('安装程序', results[0]['detail'])
        logger.info('安装包形态用例完成')

    def test_partial_failure_does_not_stop_others(self):
        # /* ===== 步骤3：一项失败不影响另一项 ===== */
        logger.info('开始部分失败用例')
        runner = FakeRunner({'pip': (1, '', 'network down'),
                             'version': (0, 'Android Debug Bridge version 1.0.41\n', '')})
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'platform-tools.zip'
            make_zip(archive)
            report = {'checks': [env.entry('packages', '运行库', True, 'missing', '缺', 'pip'),
                                 env.entry('adb', 'ADB', True, 'missing', '缺', 'adb')]}
            results = install_missing(report, tmp, runner=runner,
                                      downloader=lambda url, target: Path(target).write_bytes(archive.read_bytes()),
                                      target_folder=Path(tmp))
        self.assertFalse(results[0]['ok'])
        self.assertTrue(results[1]['ok'])
        logger.info('部分失败用例完成')

    def test_no_action_when_nothing_missing(self):
        # /* ===== 步骤4：没有缺失项时不执行任何安装 ===== */
        logger.info('开始无缺失用例')
        runner = FakeRunner()
        report = {'checks': [env.entry('adb', 'ADB', True, 'ok', '正常')]}
        self.assertEqual(install_missing(report, '.', runner=runner), [])
        self.assertEqual(runner.calls, [])
        logger.info('无缺失用例完成')


class DescribeTests(unittest.TestCase):
    def test_marks_each_state(self):
        # /* ===== 步骤1：文字摘要用符号区分状态 ===== */
        logger.info('开始摘要用例')
        report = {'checks': [env.entry('a', '甲', True, 'ok', '正常'),
                             env.entry('b', '乙', True, 'missing', '缺了', 'adb'),
                             env.entry('c', '丙', False, 'warn', '注意一下'),
                             env.entry('d', '丁', False, 'unknown', '未检查')]}
        text = describe(report)
        self.assertIn('✓ 甲', text)
        self.assertIn('✗ 乙：缺了（可自动安装）', text)
        self.assertIn('! 丙', text)
        self.assertIn('· 丁', text)
        logger.info('摘要用例完成')


if __name__ == '__main__':
    unittest.main()