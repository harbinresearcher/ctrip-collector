"""输出目录带 8.3 短名时，运行历史库不能被判成「越界」。"""
import ctypes
import logging
import tempfile
import unittest
from pathlib import Path

from workbench_run_history import WorkbenchRunHistory

logger = logging.getLogger(__name__)


def short_name(path):
    # 用 Windows 的 8.3 短名路径复现 CI 上的 RUNNER~1 场景。
    buffer = ctypes.create_unicode_buffer(1024)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, 1024)
    return buffer.value if length else ''


class ShortPathTests(unittest.TestCase):
    def test_short_name_output_directory_still_works(self):
        # /* ===== 步骤1：用短名目录当输出目录；数据源：临时目录的 8.3 别名；操作：1) 建表可读 ===== */
        logger.info('开始 8.3 短名目录测试')
        with tempfile.TemporaryDirectory() as tmp:
            alias = short_name(tmp)
            if not alias or alias.lower() == str(tmp).lower():
                self.skipTest('本机没有可用的 8.3 短名')
            history = WorkbenchRunHistory(Path(alias))
            # 1.1 关键：短名目录会被 resolve() 展开成长名，
            #     守卫若拿「解析后的父目录」比「未解析的父目录」就会误判越界。
            with history.database(write=True) as db:
                db.execute('CREATE TABLE IF NOT EXISTS workbench_runs (id INTEGER PRIMARY KEY)')
                db.execute('INSERT INTO workbench_runs DEFAULT VALUES')
            with history.database() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM workbench_runs').fetchone()[0], 1)
        logger.info('8.3 短名目录测试完成')


if __name__ == '__main__':
    unittest.main()