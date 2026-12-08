"""输出目录备份：数据库走 VACUUM INTO，其余证据原样复制，清单可复核。"""
import json
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backup_data import backup_output, file_sha256, table_counts, verify_backup

logger = logging.getLogger(__name__)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / 'output'
        self.source.mkdir()
        connection = sqlite3.connect(self.source / 'reviews.sqlite3')
        connection.execute('CREATE TABLE reviews (id INTEGER PRIMARY KEY, text TEXT)')
        connection.executemany('INSERT INTO reviews (text) VALUES (?)', [('a',), ('b',), ('c',)])
        connection.commit()
        connection.close()
        (self.source / 'discovery-sight-1.json').write_text('{"objects": []}', encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def test_backup_copies_database_and_files(self):
        # /* ===== 步骤1：备份；数据源：临时输出目录；操作：1) 备份 2) 核对行数与文件 ===== */
        logger.info('开始备份测试')
        destination = self.root / 'backup'
        manifest = backup_output(self.source, destination)
        self.assertEqual(manifest['databases']['reviews.sqlite3'], {'reviews': 3})
        self.assertEqual(table_counts(destination / 'reviews.sqlite3'), {'reviews': 3})
        self.assertEqual((destination / 'discovery-sight-1.json').read_text('utf-8'), '{"objects": []}')
        self.assertTrue((destination / 'backup-manifest.json').is_file())
        logger.info('备份测试完成')

    def test_verify_detects_tampering(self):
        # /* ===== 步骤2：篡改备份；数据源：同一份清单；操作：1) 核对应报错 ===== */
        logger.info('开始备份核对测试')
        destination = self.root / 'backup'
        backup_output(self.source, destination)
        self.assertTrue(verify_backup(destination)['ok'])
        with open(destination / 'reviews.sqlite3', 'ab') as stream:
            stream.write(b'tampered')
        result = verify_backup(destination)
        self.assertFalse(result['ok'])
        self.assertTrue(any('reviews.sqlite3' in problem for problem in result['problems']))
        logger.info('备份核对测试完成')

    def test_backup_refuses_nested_or_occupied_destination(self):
        # /* ===== 步骤3：非法目标；数据源：源目录内部/已占用目录；操作：1) 拒绝 ===== */
        logger.info('开始非法备份目标测试')
        with self.assertRaisesRegex(ValueError, '子目录|本身'):
            backup_output(self.source, self.source / 'inner')
        occupied = self.root / 'occupied'
        occupied.mkdir()
        (occupied / 'keep.txt').write_text('x', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '不为空'):
            backup_output(self.source, occupied)
        logger.info('非法备份目标测试完成')

    def test_manifest_records_digest(self):
        # /* ===== 步骤4：清单摘要；数据源：备份目录；操作：1) 摘要与文件一致 ===== */
        logger.info('开始清单摘要测试')
        destination = self.root / 'backup'
        manifest = backup_output(self.source, destination)
        expected = file_sha256(destination / 'discovery-sight-1.json')
        self.assertEqual(manifest['files']['discovery-sight-1.json']['sha256'], expected)
        logger.info('清单摘要测试完成')


if __name__ == '__main__':
    unittest.main()