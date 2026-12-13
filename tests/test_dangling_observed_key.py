"""本次任务的观察键指向已不存在的评论时，导出不能整份失败。"""
import csv
import io
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from mobile_scoped_store import MobileScopedStore, write_review_csv

logger = logging.getLogger(__name__)


class DanglingObservedKeyTests(unittest.TestCase):
    def _export(self, observed_extra):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            store = MobileScopedStore(folder, 'sight', '123')
            scope = store.scope
            try:
                store.start_run('r1', '地点')
                row = {'author': '作者', 'date': '2026年09月', 'date_kind': 'review_date', 'rating': '5.0',
                       'content': '正文内容很长很长很长很长', 'has_expand': 0,
                       'raw_texts': ['作者', '5.0', '正文内容很长很长很长很长'], 'card_fields': {}}
                store.save('地点', [row], 'raw/r1/00000.xml', observed_keys={}, run_id='r1')
                store.finish_run('r1', 'target_reached')
            finally:
                store.close()
            db = sqlite3.connect(str(folder / 'reviews.sqlite3'))
            try:
                db.row_factory = sqlite3.Row
                key = db.execute('SELECT key FROM reviews_scoped').fetchone()[0]
                observed = {key: 'raw/r1/00000.xml', **{extra: 'raw/r1/00001.xml'
                                                        for extra in observed_extra}}
                buffer = io.StringIO()
                write_review_csv(db, 'sight', scope, buffer, observed)
                return list(csv.DictReader(io.StringIO(buffer.getvalue())))
            finally:
                db.close()

    def test_missing_key_is_skipped(self):
        # /* ===== 步骤1：观察键里混入已不在库里的评论；数据源：临时库；操作：1) 导出仍成功 ===== */
        logger.info('开始悬空观察键测试')
        # 1.1 原实现 rows[key] 抛 KeyError，整份样本 CSV 导不出来。
        rows = self._export(['dead-beef-key'])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['content'], '正文内容很长很长很长很长')
        logger.info('悬空观察键测试完成')

    def test_all_keys_exist_keeps_output(self):
        # /* ===== 步骤2：键都存在时行为不变 ===== */
        logger.info('开始正常观察键回归测试')
        rows = self._export([])
        self.assertEqual(len(rows), 1)
        logger.info('正常观察键回归测试完成')


if __name__ == '__main__':
    unittest.main()