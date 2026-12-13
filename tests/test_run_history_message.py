"""运行历史库损坏时，报错要指出文件与恢复办法。"""
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from workbench_run_history import WorkbenchRunHistory

logger = logging.getLogger(__name__)


class RunHistoryMessageTests(unittest.TestCase):
    def test_corrupt_database_names_file_and_recovery(self):
        # /* ===== 步骤1：把运行历史库写成垃圾；数据源：临时目录；操作：1) 读历史 2) 看提示 ===== */
        logger.info('开始运行历史损坏提示测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'workbench-runs.sqlite3').write_bytes(b'C' * 300)
            history = WorkbenchRunHistory(folder)
            with self.assertRaises(RuntimeError) as caught:
                # sqlite 是惰性的：必须真的读一次才会碰到损坏的文件。
                with history.database() as db:
                    db.execute('SELECT COUNT(*) FROM workbench_runs').fetchone()
            message = str(caught.exception)
            # 1.1 关键：要指出是哪个库、可以删掉重建，而不是只说「请检查输出目录」。
            self.assertIn('workbench-runs.sqlite3', message)
            self.assertIn('删除该文件', message)
            self.assertIn('采集数据不受影响', message)
            self.assertIsInstance(caught.exception.__cause__, sqlite3.Error)
        logger.info('运行历史损坏提示测试完成')

    def test_healthy_database_is_unaffected(self):
        # /* ===== 步骤2：正常库照常工作；数据源：同构造；操作：1) 建表可读 ===== */
        logger.info('开始运行历史正常路径测试')
        with tempfile.TemporaryDirectory() as tmp:
            history = WorkbenchRunHistory(Path(tmp))
            with history.database(write=True) as db:
                db.execute('CREATE TABLE IF NOT EXISTS workbench_runs (id INTEGER PRIMARY KEY)')
            with history.database() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM workbench_runs').fetchone()[0], 0)
        logger.info('运行历史正常路径测试完成')


if __name__ == '__main__':
    unittest.main()