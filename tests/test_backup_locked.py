"""数据库被占用时备份要给出可读提示，并且不留半份备份。"""
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backup_data import backup_output, verify_backup

logger = logging.getLogger(__name__)


class BackupLockedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / 'output'
        self.source.mkdir()
        connection = sqlite3.connect(self.source / 'reviews.sqlite3')
        connection.execute('CREATE TABLE reviews (id INTEGER PRIMARY KEY, text TEXT)')
        connection.execute("INSERT INTO reviews (text) VALUES ('a')")
        connection.commit()
        connection.close()
        # 大量普通证据文件：用来验证「数据库排在前面、失败不留半成品」。
        for index in range(20):
            (self.source / f'report-{index:03d}.json').write_text('{}', encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def test_locked_database_gives_readable_error(self):
        # /* ===== 步骤1：持有写锁时备份；数据源：临时目录；操作：1) 报可读错误 2) 不留备份 ===== */
        logger.info('开始占用数据库备份测试')
        holder = sqlite3.connect(str(self.source / 'reviews.sqlite3'), isolation_level=None, timeout=1)
        holder.execute('BEGIN EXCLUSIVE')
        destination = self.root / 'backup'
        try:
            with self.assertRaises(ValueError) as caught:
                backup_output(self.source, destination)
        finally:
            holder.execute('ROLLBACK')
            holder.close()
        message = str(caught.exception)
        # 1.1 关键：不能再把 sqlite 的原文甩出去。
        self.assertIn('数据库暂时无法备份', message)
        self.assertIn('reviews.sqlite3', message)
        self.assertIsInstance(caught.exception.__cause__, sqlite3.Error)
        # 1.2 失败后不留半份备份，否则重试会撞「备份目录已存在且不为空」。
        self.assertFalse(destination.exists())
        logger.info('占用数据库备份测试完成')

    def test_retry_succeeds_after_lock_released(self):
        # /* ===== 步骤2：锁释放后重试；数据源：同上；操作：1) 备份成功且可复核 ===== */
        logger.info('开始加锁失败后重试测试')
        holder = sqlite3.connect(str(self.source / 'reviews.sqlite3'), isolation_level=None, timeout=1)
        holder.execute('BEGIN EXCLUSIVE')
        destination = self.root / 'backup'
        try:
            with self.assertRaises(ValueError):
                backup_output(self.source, destination)
        finally:
            holder.execute('ROLLBACK')
            holder.close()
        manifest = backup_output(self.source, destination)
        self.assertEqual(manifest['databases']['reviews.sqlite3'], {'reviews': 1})
        self.assertTrue(verify_backup(destination)['ok'])
        logger.info('加锁失败后重试测试完成')

    def test_existing_empty_destination_keeps_directory(self):
        # /* ===== 步骤3：使用者自建的空目录；数据源：同上；操作：1) 失败只清文件，删目录留给使用者 ===== */
        logger.info('开始自建目录清理测试')
        holder = sqlite3.connect(str(self.source / 'reviews.sqlite3'), isolation_level=None, timeout=1)
        holder.execute('BEGIN EXCLUSIVE')
        destination = self.root / 'backup'
        destination.mkdir()
        try:
            with self.assertRaises(ValueError):
                backup_output(self.source, destination)
        finally:
            holder.execute('ROLLBACK')
            holder.close()
        self.assertTrue(destination.is_dir())
        self.assertEqual(list(destination.iterdir()), [])
        logger.info('自建目录清理测试完成')


if __name__ == '__main__':
    unittest.main()