"""--url-file 为空时必须在参数层报错，不能掉进「无模式」分支去开桌面窗口。"""
import logging
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent


def run(*arguments, timeout=60):
    return subprocess.run([sys.executable, str(ROOT / 'app.py'), *arguments],
                          capture_output=True, text=True, encoding='utf-8', errors='replace',
                          cwd=str(ROOT), timeout=timeout)


class UrlFileTests(unittest.TestCase):
    def test_empty_file_is_rejected(self):
        # /* ===== 步骤1：空文件；数据源：临时文件；操作：1) exit 2 2) 明确提示 3) 不启动桌面 ===== */
        logger.info('开始空 url-file 用例')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / 'urls.txt'
            source.write_text('', encoding='utf-8')
            result = run('--url-file', str(source), '--limit', '1', '--output', tmp)
            # 1.1 旧实现会落到最后的 else 分支启动桌面窗口，命令行表现为挂住。
            self.assertEqual(result.returncode, 2, result.stdout[-300:] + result.stderr[-300:])
            self.assertIn('没有可用的链接', result.stderr)
        logger.info('空 url-file 用例完成')

    def test_blank_lines_only_is_rejected(self):
        # /* ===== 步骤2：只有空白行也算空 ===== */
        logger.info('开始空白 url-file 用例')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / 'urls.txt'
            source.write_text('\n   \n\t\n', encoding='utf-8')
            result = run('--url-file', str(source), '--limit', '1', '--output', tmp)
            self.assertEqual(result.returncode, 2, result.stdout[-300:] + result.stderr[-300:])
            self.assertIn('没有可用的链接', result.stderr)
        logger.info('空白 url-file 用例完成')

    def test_bad_link_still_reports_link_error(self):
        # /* ===== 步骤3：文件里有内容但链接不合法时，报的是链接错误而不是「文件为空」 ===== */
        logger.info('开始坏链接用例')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / 'urls.txt'
            source.write_text('not a url\n', encoding='utf-8')
            result = run('--url-file', str(source), '--limit', '1', '--output', tmp)
            self.assertEqual(result.returncode, 1, result.stdout[-300:] + result.stderr[-300:])
            self.assertIn('携程', result.stderr)
            self.assertNotIn('没有可用的链接', result.stderr)
        logger.info('坏链接用例完成')


if __name__ == '__main__':
    unittest.main()