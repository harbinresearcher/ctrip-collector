"""数据库文件损坏时，只读命令必须用退出码报错，不能当成「没有数据」。"""
import logging
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent


def run(*arguments):
    return subprocess.run([sys.executable, str(ROOT / 'app.py'), *arguments],
                          capture_output=True, text=True, encoding='utf-8', errors='replace',
                          cwd=str(ROOT), timeout=180)


class UnreadableDatabaseTests(unittest.TestCase):
    def test_audit_reports_unreadable_database(self):
        # /* ===== 步骤1：损坏的 sqlite；数据源：临时目录；操作：1) 必须 exit 1 且有提示 ===== */
        logger.info('开始对账坏库用例')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'network.sqlite3').write_text('not a database', encoding='utf-8')
            (folder / 'reviews.sqlite3').write_text('not a database', encoding='utf-8')
            result = run('--audit', '--output', tmp)
            # 1.1 旧实现返回 0，脚本会把「读不到」当成「采集完整」。
            self.assertEqual(result.returncode, 1, result.stdout[-300:] + result.stderr[-300:])
            self.assertIn('读不出来', result.stderr)
        logger.info('对账坏库用例完成')

    def test_phone_queue_reports_unreadable_database(self):
        # /* ===== 步骤2：手机库损坏；操作：1) 必须 exit 1 且有提示 ===== */
        logger.info('开始队列坏库用例')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'reviews.sqlite3').write_text('not a database', encoding='utf-8')
            result = run('--phone-queue', '--output', tmp)
            self.assertEqual(result.returncode, 1, result.stdout[-300:] + result.stderr[-300:])
            self.assertIn('读不出来', result.stderr)
        logger.info('队列坏库用例完成')

    def test_healthy_folder_still_passes(self):
        # /* ===== 步骤3：空目录（没有数据库）不是错误 ===== */
        logger.info('开始空目录用例')
        with tempfile.TemporaryDirectory() as tmp:
            for arguments in (('--audit',), ('--phone-queue',)):
                with self.subTest(arguments=arguments):
                    result = run(*arguments, '--output', tmp)
                    self.assertEqual(result.returncode, 0, result.stdout[-300:] + result.stderr[-300:])
        logger.info('空目录用例完成')


if __name__ == '__main__':
    unittest.main()