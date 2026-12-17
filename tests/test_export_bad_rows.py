"""坏行让导出失败时，报错要指明是哪一行、哪个评论。

保持既有约定：data 解析失败 => 导出失败、旧导出保持可用、不留临时文件（test_network 已覆盖）。
本文件只补「说得清」：报错要带对象键、rowid 与 comment_id，观察记录要带来源。
"""
import json
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from network import export_records, export_review_observations

logger = logging.getLogger(__name__)


def make_database(folder, reviews=(), observations=()):
    db = sqlite3.connect(Path(folder) / 'network.sqlite3')
    db.execute('CREATE TABLE IF NOT EXISTS network_reviews (object_key TEXT, comment_id TEXT, '
               'data TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(object_key,comment_id))')
    db.execute('CREATE TABLE IF NOT EXISTS network_review_observations (object_key TEXT, comment_id TEXT, '
               'source_method TEXT, data TEXT NOT NULL, fetched_at TEXT NOT NULL)')
    for identity, raw in reviews:
        db.execute('INSERT OR REPLACE INTO network_reviews VALUES(?,?,?,?)', ('sight-1', identity, raw, 't1'))
    for identity, raw in observations:
        db.execute('INSERT INTO network_review_observations VALUES(?,?,?,?,?)',
                   ('sight-1', identity, 'public_comment_api', raw, 't1'))
    db.commit()
    return db


class CorruptRowMessageTests(unittest.TestCase):
    def test_review_error_names_row_and_comment(self):
        # /* ===== 步骤1：坏行报错内容；数据源：一条好一条坏；操作：1) 抛 ValueError 2) 带 rowid/comment_id ===== */
        logger.info('开始点评坏行报错用例')
        with tempfile.TemporaryDirectory() as folder:
            db = make_database(folder, reviews=[('a', json.dumps({'commentId': 'a'})), ('bad-7', '{"broken": ')])
            try:
                with self.assertRaises(ValueError) as caught:
                    export_records(db, 'sight-1', Path(folder))
            finally:
                db.close()
            message = str(caught.exception)
            # 1.1 旧实现只抛 JSONDecodeError("Expecting value: line 1 column 12")。
            self.assertIn('sight-1', message)
            self.assertIn('comment_id=bad-7', message)
            self.assertIn('rowid=', message)
            self.assertIn('Expecting value', message)
            self.assertIn('未覆盖已有导出', message)
        logger.info('点评坏行报错用例完成')

    def test_observation_error_names_source(self):
        # /* ===== 步骤2：观察记录报错；数据源：坏观察行；操作：1) 抛 ValueError 2) 带来源 ===== */
        logger.info('开始观察坏行报错用例')
        with tempfile.TemporaryDirectory() as folder:
            db = make_database(folder, observations=[('bad-9', '{oops')])
            try:
                with self.assertRaises(ValueError) as caught:
                    export_review_observations(db, 'sight-1', Path(folder))
            finally:
                db.close()
            message = str(caught.exception)
            self.assertIn('comment_id=bad-9', message)
            self.assertIn('public_comment_api', message)
        logger.info('观察坏行报错用例完成')

    def test_previous_export_survives_and_no_temp_files(self):
        # /* ===== 步骤3：契约不变；数据源：先成功再插入坏行；操作：1) 旧导出仍可用 2) 无临时文件 ===== */
        logger.info('开始旧导出保留用例')
        with tempfile.TemporaryDirectory() as folder:
            db = make_database(folder, reviews=[('a', json.dumps({'content': '旧正文'}))])
            try:
                jsonl, csv_path = export_records(db, 'sight-1', Path(folder))
                db.execute('INSERT OR REPLACE INTO network_reviews VALUES(?,?,?,?)',
                           ('sight-1', 'b', '{not json', 't1'))
                db.commit()
                with self.assertRaises(ValueError):
                    export_records(db, 'sight-1', Path(folder))
            finally:
                db.close()
            self.assertEqual(list(Path(folder).glob('*.tmp')), [])
            self.assertIn('旧正文', Path(jsonl).read_text(encoding='utf-8'))
            self.assertIn('旧正文', Path(csv_path).read_text(encoding='utf-8-sig'))
        logger.info('旧导出保留用例完成')


if __name__ == '__main__':
    unittest.main()