"""对账入口的路径错误要能区分「没有这个目录」和「传进来的是文件」。"""
import logging
import tempfile
import unittest
from pathlib import Path

from coverage_audit import write_coverage_audit

logger = logging.getLogger(__name__)


class AuditPathErrorTests(unittest.TestCase):
    def test_missing_directory_says_missing(self):
        # /* ===== 步骤1：目录不存在；数据源：临时路径；操作：1) 报「不存在」 ===== */
        logger.info('开始目录不存在测试')
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / 'nope'
            with self.assertRaises(ValueError) as caught:
                write_coverage_audit(missing, persist=False)
            self.assertIn('不存', str(caught.exception))
            self.assertNotIn('不是目录', str(caught.exception))
        logger.info('目录不存在测试完成')

    def test_file_path_says_not_a_directory(self):
        # /* ===== 步骤2：传进来的是文件；数据源：临时文件；操作：1) 报「不是目录」 ===== */
        logger.info('开始路径是文件测试')
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'file.txt'
            target.write_text('x', encoding='utf-8')
            with self.assertRaises(ValueError) as caught:
                write_coverage_audit(target, persist=False)
            # 2.1 关键：不能再说「不存在」，否则使用者会去查有没有建目录，而不是查传参。
            self.assertIn('输出路径不是目录', str(caught.exception))
            self.assertIn('file.txt', str(caught.exception))
        logger.info('路径是文件测试完成')


if __name__ == '__main__':
    unittest.main()