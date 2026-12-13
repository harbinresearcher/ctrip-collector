"""旧版本库（缺 has_expand 列）下，复查清单与预览筛选都不能报错。"""
import io
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from workbench_preview import read_mobile_preview, write_pending_csv

logger = logging.getLogger(__name__)


def old_schema_database(folder, with_observations=False):
    db = sqlite3.connect(str(Path(folder) / 'reviews.sqlite3'))
    db.executescript("""
        CREATE TABLE reviews_scoped (key TEXT PRIMARY KEY, kind TEXT, scope TEXT, object_id TEXT,
            place TEXT, author TEXT, date TEXT, date_kind TEXT, rating TEXT, content TEXT,
            raw_texts TEXT, source TEXT, captured_at TEXT);
    """)
    db.execute("INSERT INTO reviews_scoped VALUES ('k1','sight','s','1','地点','作者','2026-09',"
               "'review_date','5.0','正文','[]','raw/r1/00000.xml','2026-12-01T00:00:00')")
    if with_observations:
        db.executescript("""
            CREATE TABLE reviews_scoped_observations (observation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_key TEXT, rating TEXT, has_expand INTEGER, raw_texts TEXT, source TEXT, captured_at TEXT);
        """)
        db.execute("INSERT INTO reviews_scoped_observations (review_key,rating,has_expand,raw_texts,source,captured_at)"
                   " VALUES ('k1','5.0',1,'[]','raw/r1/00000.xml','2026-12-01T00:00:00')")
    db.commit()
    db.close()


class OldSchemaTests(unittest.TestCase):
    def test_pending_csv_without_column(self):
        # /* ===== 步骤1：主表没有 has_expand；数据源：旧库；操作：1) 不抛 OperationalError ===== */
        logger.info('开始旧库复查清单测试')
        with tempfile.TemporaryDirectory() as tmp:
            old_schema_database(tmp)
            buffer = io.StringIO()
            # 1.1 原实现直接引用 reviews_scoped.has_expand → no such column。
            write_pending_csv(Path(tmp), None, buffer)
            self.assertEqual(len(buffer.getvalue().splitlines()), 1)
        logger.info('旧库复查清单测试完成')

    def test_pending_csv_uses_observations(self):
        # /* ===== 步骤2：有观察表时按观察判定折叠 ===== */
        logger.info('开始旧库观察兜底测试')
        with tempfile.TemporaryDirectory() as tmp:
            old_schema_database(tmp, with_observations=True)
            buffer = io.StringIO()
            write_pending_csv(Path(tmp), None, buffer)
            rows = buffer.getvalue().splitlines()
            self.assertEqual(len(rows), 2)
            self.assertIn('k1', rows[1])
        logger.info('旧库观察兜底测试完成')

    def test_preview_filter_without_column(self):
        # /* ===== 步骤3：预览按折叠筛选也不报错 ===== */
        logger.info('开始旧库预览筛选测试')
        with tempfile.TemporaryDirectory() as tmp:
            old_schema_database(tmp)
            result = read_mobile_preview(Path(tmp), scoped=True, review_state='pending')
            self.assertEqual(result['items'], [])
            # 旧库没有折叠证据：整行计入 total，但没有 pending/expanded。
            self.assertEqual(result['fold_counts'], dict(total=1, pending=0, expanded=0))
        logger.info('旧库预览筛选测试完成')


if __name__ == '__main__':
    unittest.main()
