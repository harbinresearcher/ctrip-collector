"""四种点评的 CSV 表头不能出现重复列（重复列会让下游按列名取值拿到错的那一份）。"""
import csv
import io
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from mobile_scoped_store import MobileScopedStore, write_review_csv

logger = logging.getLogger(__name__)


class ReviewCsvColumnTests(unittest.TestCase):
    def _export(self, kind):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            store = MobileScopedStore(folder, kind, '123')
            scope = store.scope
            try:
                run = f'r-{kind}'
                store.start_run(run, '地点')
                row = {'author': '作者', 'date': '2026年09月', 'date_kind': 'review_date', 'rating': '5.0',
                       'content': '正文内容很长很长很长很长', 'has_expand': 0,
                       'raw_texts': ['作者', '5.0', '正文内容很长很长很长很长'], 'card_fields': {}}
                store.save('地点', [row], f'raw/{run}/00000.xml', observed_keys={}, run_id=run)
                store.finish_run(run, 'target_reached')
            finally:
                store.close()
            buffer = io.StringIO()
            db = sqlite3.connect(str(folder / 'reviews.sqlite3'))
            try:
                db.row_factory = sqlite3.Row
                write_review_csv(db, kind, scope, buffer, None)
            finally:
                # Windows 上库文件还开着时临时目录删不掉，必须先关。
                db.close()
            text = buffer.getvalue()
        return next(csv.reader(io.StringIO(text))), list(csv.DictReader(io.StringIO(text)))

    def test_no_duplicate_columns(self):
        # /* ===== 步骤1：四种点评各导出一份；数据源：临时库；操作：1) 表头无重复 2) 有数据行 ===== */
        logger.info('开始 CSV 表头重复列测试')
        for kind in ('sight', 'restaurant', 'hotel', 'shopping'):
            with self.subTest(kind=kind):
                header, rows = self._export(kind)
                duplicates = sorted(name for name in set(header) if name and header.count(name) > 1)
                # 1.1 CARD_FIELDS 与各类型附加列叠加时最容易撞名，撞了要在这里先炸。
                self.assertEqual(duplicates, [], f'{kind} 表头重复列：{duplicates}')
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['content'], '正文内容很长很长很长很长')
        logger.info('CSV 表头重复列测试完成')

    def test_kind_specific_columns_present(self):
        # /* ===== 步骤2：各类型自己的列确实在表头里 ===== */
        logger.info('开始类型专属列测试')
        expected = {'sight': {'visit_activities_display', 'full_text_entry_observed'},
                    'restaurant': {'review_spend_per_person_display', 'full_text_entry_observed',
                                   'thread_comment_count_display'},
                    'hotel': {'latest_has_expand'}}
        for kind, columns in expected.items():
            with self.subTest(kind=kind):
                header, _ = self._export(kind)
                missing = columns - set(header)
                self.assertEqual(missing, set(), f'{kind} 缺少列：{missing}')
        logger.info('类型专属列测试完成')


if __name__ == '__main__':
    unittest.main()