"""只有 App 采集结果时，覆盖统计必须带上手机侧（命令行与工作台同口径）。"""
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from coverage_report import write_coverage_report

logger = logging.getLogger(__name__)


def mobile_only_database(folder):
    db = sqlite3.connect(str(Path(folder) / 'reviews.sqlite3'))
    db.executescript("""
        CREATE TABLE reviews_scoped (key TEXT PRIMARY KEY, kind TEXT, scope TEXT, object_id TEXT,
            place TEXT, author TEXT, date TEXT, date_kind TEXT, rating TEXT, content TEXT,
            has_expand INTEGER, raw_texts TEXT, source TEXT, captured_at TEXT);
    """)
    db.execute("INSERT INTO reviews_scoped VALUES ('k1','sight','s','1','地点','作者','2026-09',"
               "'review_date','5.0','正文','0','[]','raw/r1/00000.xml','2026-12-01T00:00:00')")
    db.commit()
    db.close()


class MobileOnlyCoverageTests(unittest.TestCase):
    def test_mobile_only_directory_counts_with_android(self):
        # /* ===== 步骤1：只有手机库；数据源：临时目录；操作：1) include_android 时成功 ===== */
        logger.info('开始仅手机数据覆盖测试')
        with tempfile.TemporaryDirectory() as tmp:
            mobile_only_database(tmp)
            report = write_coverage_report(Path(tmp), include_android=True)
            # 1.1 关键：这正是命令行的调用方式，否则会报「没有…或已有手机采集结果」。
            self.assertEqual(report['android']['review_database'], 'read')
        logger.info('仅手机数据覆盖测试完成')

    def test_without_android_flag_reports_missing(self):
        # /* ===== 步骤2：不带手机侧时仍报缺数据（保留原语义） ===== */
        logger.info('开始不含手机侧测试')
        with tempfile.TemporaryDirectory() as tmp:
            mobile_only_database(tmp)
            with self.assertRaises(ValueError) as caught:
                write_coverage_report(Path(tmp), include_android=False)
            self.assertIn('没有网络评论数据库', str(caught.exception))
        logger.info('不含手机侧测试完成')


if __name__ == '__main__':
    unittest.main()