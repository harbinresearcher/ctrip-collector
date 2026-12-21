"""校验结果的措辞：文件被换成同名目录时不说「缺失」。

--verify-backup 在备份目录里遇到「路径还在、但不是普通文件」（例如被替换成目录）
时，原来和真正缺失一样只报「缺失」，使用者会去找一个其实还在的路径。
"""
import json
import logging
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from backup_data import backup_output, verify_backup

logger = logging.getLogger(__name__)


def make_backup(root):
    source = Path(root) / 'output'
    source.mkdir()
    (source / 'sight-1-object.json').write_text(json.dumps({'kind': 'sight', 'resource_id': 1}),
                                                encoding='utf-8')
    with closing(sqlite3.connect(source / 'reviews.sqlite3')) as db, db:
        db.execute('CREATE TABLE reviews (id INTEGER PRIMARY KEY)')
        db.execute('INSERT INTO reviews DEFAULT VALUES')
    destination = Path(root) / 'backup'
    backup_output(source, destination)
    return destination


class AbsentReasonTests(unittest.TestCase):
    def test_file_replaced_by_directory_says_not_a_regular_file(self):
        # /* ===== 步骤1：普通文件被换成目录；数据源：备份目录；操作：1) 不报缺失 2) 报不是普通文件 ===== */
        logger.info('开始目录顶替文件用例')
        with tempfile.TemporaryDirectory() as folder:
            backup = make_backup(folder)
            path = backup / 'sight-1-object.json'
            path.unlink()
            path.mkdir()
            result = verify_backup(backup)
            self.assertFalse(result['ok'])
            self.assertIn('sight-1-object.json: 不是普通文件', result['problems'])
            self.assertNotIn('sight-1-object.json: 缺失', result['problems'])
        logger.info('目录顶替文件用例完成')

    def test_missing_file_still_says_missing(self):
        # /* ===== 步骤2：真缺失；数据源：删除文件；操作：1) 仍报缺失 ===== */
        logger.info('开始真缺失用例')
        with tempfile.TemporaryDirectory() as folder:
            backup = make_backup(folder)
            (backup / 'sight-1-object.json').unlink()
            result = verify_backup(backup)
            self.assertIn('sight-1-object.json: 缺失', result['problems'])
        logger.info('真缺失用例完成')

    def test_database_replaced_by_directory_says_not_a_regular_file(self):
        # /* ===== 步骤3：数据库被换成目录；数据源：备份目录；操作：1) 报不是普通文件 2) 不再连库 ===== */
        logger.info('开始目录顶替数据库用例')
        with tempfile.TemporaryDirectory() as folder:
            backup = make_backup(folder)
            path = backup / 'reviews.sqlite3'
            path.unlink()
            path.mkdir()
            result = verify_backup(backup)
            self.assertFalse(result['ok'])
            self.assertIn('reviews.sqlite3: 不是普通文件', result['problems'])
        logger.info('目录顶替数据库用例完成')


if __name__ == '__main__':
    unittest.main()