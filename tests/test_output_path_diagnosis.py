"""--output 指向文件时的诊断：要说是「路径是文件」，不是「文件已存在无法创建」。"""
import logging
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from environment_check import probe_output

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent


def run(*arguments):
    return subprocess.run([sys.executable, str(ROOT / 'app.py'), *arguments],
                          capture_output=True, text=True, encoding='utf-8', errors='replace',
                          cwd=str(ROOT), timeout=120)


class OutputPathDiagnosisTests(unittest.TestCase):
    def test_cli_reports_file_output_clearly(self):
        # /* ===== 步骤1：--output 是文件；数据源：临时文件；操作：1) exit 2 2) 提示指明是文件 ===== */
        logger.info('开始输出路径诊断用例')
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'not-a-dir.txt'
            target.write_text('x', encoding='utf-8')
            for arguments in (('--audit',), ('--check-env',), ('--phone-queue',)):
                with self.subTest(arguments=arguments):
                    result = run(*arguments, '--output', str(target))
                    # 1.1 旧实现里 --audit 会抛 OSError 原文，--desktop 会落到资源管理器错误。
                    self.assertEqual(result.returncode, 2, result.stdout[-300:] + result.stderr[-300:])
                    self.assertIn('是一个文件', result.stderr)
        logger.info('输出路径诊断用例完成')

    def test_self_check_entry_explains_file_conflict(self):
        # /* ===== 步骤2：自检条目的说明也要说清冲突 ===== */
        logger.info('开始自检条目用例')
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'occupied.txt'
            target.write_text('x', encoding='utf-8')
            item = probe_output(str(target))
            self.assertEqual(item['state'], 'missing')
            self.assertIn('是一个文件', item['detail'])
        logger.info('自检条目用例完成')

    def test_directory_output_still_ok(self):
        # /* ===== 步骤3：正常目录不受影响 ===== */
        logger.info('开始正常目录用例')
        with tempfile.TemporaryDirectory() as tmp:
            item = probe_output(tmp)
            self.assertEqual(item['state'], 'ok', item)
        logger.info('正常目录用例完成')


if __name__ == '__main__':
    unittest.main()