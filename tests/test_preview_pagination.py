"""预览分页：翻完全部页必须不重不漏，最后一页 has_more=False。"""
import json
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from workbench_preview import read_preview

logger = logging.getLogger(__name__)


def build_database(folder, count):
    db = sqlite3.connect(str(Path(folder) / 'network.sqlite3'))
    db.execute('CREATE TABLE network_reviews (object_key TEXT, comment_id TEXT, data TEXT, fetched_at TEXT)')
    for index in range(count):
        db.execute('INSERT INTO network_reviews VALUES (?,?,?,?)',
                   (f'sight-{index % 7 + 1}', str(1000 + index),
                    json.dumps({'commentId': str(1000 + index), 'content': f'正文 {index}'}, ensure_ascii=False),
                    '2026-12-13T00:00:00+00:00'))
    db.commit()
    db.close()


class PreviewPaginationTests(unittest.TestCase):
    def _walk(self, count):
        with tempfile.TemporaryDirectory() as tmp:
            build_database(tmp, count)
            seen, duplicates, pages = [], 0, 0
            cursor = None
            while True:
                page = read_preview(Path(tmp), before=cursor)
                pages += 1
                rows = [(item['object_key'], item['comment_id']) for item in page['items']]
                if not rows:
                    break
                for row in rows:
                    if row in seen:
                        duplicates += 1
                seen.extend(rows)
                if not page['has_more']:
                    break
                cursor = page['next_cursor']
                self.assertLess(pages, 100, '分页疑似死循环')
            return seen, duplicates, pages

    def test_full_walk_covers_every_row_once(self):
        # /* ===== 步骤1：45 行分三页翻完；数据源：临时网络库；操作：1) 不重不漏 ===== */
        logger.info('开始预览分页完整性测试')
        seen, duplicates, pages = self._walk(45)
        # 1.1 分页边界最容易出现「最后一页丢一行」或「相邻页重复一行」。
        self.assertEqual(len(seen), 45)
        self.assertEqual(len(set(seen)), 45)
        self.assertEqual(duplicates, 0)
        self.assertEqual(pages, 3)
        logger.info('预览分页完整性测试完成：%s 页', pages)

    def test_exact_page_multiple_ends_without_empty_page(self):
        # /* ===== 步骤2：正好 20 行时不应再多翻一页空页 ===== */
        logger.info('开始整页边界测试')
        seen, duplicates, pages = self._walk(20)
        self.assertEqual(len(seen), 20)
        self.assertEqual(pages, 1)
        logger.info('整页边界测试完成')

    def test_empty_database_has_no_more(self):
        # /* ===== 步骤3：空库；数据源：同构造；操作：1) has_more=False ===== */
        logger.info('开始空库分页测试')
        with tempfile.TemporaryDirectory() as tmp:
            build_database(tmp, 0)
            page = read_preview(Path(tmp))
            self.assertEqual(page['items'], [])
            self.assertFalse(page['has_more'])
        logger.info('空库分页测试完成')


if __name__ == '__main__':
    unittest.main()