"""手机侧预览分页：逐对象翻完不重不漏，折叠筛选计数与条目一致。"""
import json
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from workbench_preview import read_mobile_preview

logger = logging.getLogger(__name__)


def build_scoped(folder, rows_per_object=(25, 20)):
    db = sqlite3.connect(str(Path(folder) / 'reviews.sqlite3'))
    db.executescript("""
        CREATE TABLE reviews_scoped (key TEXT PRIMARY KEY, kind TEXT, scope TEXT, object_id TEXT,
            identity_source TEXT, place TEXT, author TEXT, date TEXT, date_kind TEXT, rating TEXT,
            content TEXT, has_expand INTEGER, raw_texts TEXT, source TEXT, captured_at TEXT);
    """)
    for object_index, count in enumerate(rows_per_object, start=1):
        for index in range(count):
            key = f'{object_index}-{index}'
            db.execute('INSERT INTO reviews_scoped VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (key, 'sight', 's', str(100 + object_index), 'x', '地点', '作者', '2026-09',
                        'review_date', '5.0', f'正文{key}', 0, '[]', 'raw/r1/00000.xml',
                        '2026-12-01T00:00:00'))
    db.commit()
    db.close()


class ScopedPreviewPaginationTests(unittest.TestCase):
    def _walk(self, folder, object_id, **kwargs):
        seen, cursor, pages = [], None, 0
        while True:
            page = read_mobile_preview(Path(folder), before=cursor, scoped=True,
                                       object_ref=f'sight-{object_id}', **kwargs)
            pages += 1
            items = page['items']
            if not items:
                break
            seen.extend(item['local_key'] for item in items)
            if not page['has_more']:
                break
            cursor = page['next_cursor']
            self.assertLess(pages, 50, '分页疑似死循环')
        return seen, pages

    def test_each_object_pages_completely(self):
        # /* ===== 步骤1：两个对象各翻一遍；数据源：临时库；操作：1) 条数对得上、不重复 ===== */
        logger.info('开始手机预览分页测试')
        with tempfile.TemporaryDirectory() as tmp:
            build_scoped(tmp)
            for object_id, expected, expected_pages in ((101, 25, 2), (102, 20, 1)):
                with self.subTest(object_id=object_id):
                    seen, pages = self._walk(tmp, object_id)
                    self.assertEqual(len(seen), expected)
                    self.assertEqual(len(set(seen)), expected)
                    # 正好 20 条时一页就够了，不该再多翻一页。
                    self.assertEqual(pages, expected_pages)
        logger.info('手机预览分页测试完成')

    def test_pending_filter_counts_match_items(self):
        # /* ===== 步骤2：折叠筛选；数据源：同构造；操作：1) fold_counts 与首次返回项数自洽 ===== */
        logger.info('开始折叠筛选计数测试')
        with tempfile.TemporaryDirectory() as tmp:
            build_scoped(tmp)
            page = read_mobile_preview(Path(tmp), scoped=True, object_ref='sight-101',
                                       review_state='pending')
            counts = page['fold_counts']
            # 2.1 库里全部 has_expand=0，所以没有待补采项。
            self.assertEqual(counts, dict(total=25, pending=0, expanded=0))
            self.assertEqual(page['items'], [])
        logger.info('折叠筛选计数测试完成')

    def test_unknown_object_returns_empty(self):
        # /* ===== 步骤3：不存在的对象；数据源：同构造；操作：1) 空列表而非报错 ===== */
        logger.info('开始未知对象测试')
        with tempfile.TemporaryDirectory() as tmp:
            build_scoped(tmp)
            page = read_mobile_preview(Path(tmp), scoped=True, object_ref='sight-999')
            self.assertEqual(page['items'], [])
            self.assertFalse(page['has_more'])
        logger.info('未知对象测试完成')


if __name__ == '__main__':
    unittest.main()
