"""数据库损坏时要明确报错，不能甩崩溃栈，也不能当成「采了 0 条」。"""
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from coverage_report import write_coverage_report

logger = logging.getLogger(__name__)


class CorruptDatabaseTests(unittest.TestCase):
    def test_unreadable_network_database_raises_value_error(self):
        # /* ===== 步骤1：损坏的 network.sqlite3；数据源：临时目录；操作：1) 明确报错 ===== */
        logger.info('开始损坏数据库测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'network.sqlite3').write_bytes(b'A' * 200)
            # 1.1 实测：原来会抛 sqlite3.DatabaseError，打包版直接弹「unhandled exception」。
            with self.assertRaises(ValueError) as caught:
                write_coverage_report(folder)
            self.assertIn('网络数据库无法读取', str(caught.exception))
            self.assertIsInstance(caught.exception.__cause__, sqlite3.Error)
            self.assertEqual([p.name for p in folder.glob('coverage-*.json')], [])
        logger.info('损坏数据库测试完成')

    def test_empty_database_still_reports_normally(self):
        # /* ===== 步骤2：正常空库；数据源：临时目录；操作：1) 照常出报告 ===== */
        logger.info('开始正常空库测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            connection = sqlite3.connect(folder / 'network.sqlite3')
            connection.execute('CREATE TABLE network_reviews (object_key TEXT, data TEXT)')
            connection.commit()
            connection.close()
            report = write_coverage_report(folder)
            self.assertEqual(report['objects'], [])
            self.assertFalse(report['complete'])
        logger.info('正常空库测试完成')


if __name__ == '__main__':
    unittest.main()