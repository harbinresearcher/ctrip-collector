"""数据库的 WAL/SHM 是运行期副作用文件，备份不应带上。"""
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backup_data import backup_output, verify_backup

logger = logging.getLogger(__name__)


class BackupSidecarTests(unittest.TestCase):
    def test_wal_and_shm_are_not_copied(self):
        # /* ===== 步骤1：源库处于 WAL 模式且有未 checkpoint 的帧；数据源：临时目录；操作：1) 备份 2) 只留快照 ===== */
        logger.info('开始 WAL 副作用文件测试')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'output'
            source.mkdir()
            connection = sqlite3.connect(str(source / 'reviews.sqlite3'))
            try:
                connection.execute('PRAGMA journal_mode=WAL')
                connection.execute('CREATE TABLE reviews (id INTEGER PRIMARY KEY, text TEXT)')
                connection.executemany('INSERT INTO reviews (text) VALUES (?)', [('a',), ('b',), ('c',)])
                connection.commit()
                # 1.1 连接不关闭：-wal/-shm 仍在磁盘上，模拟「采集刚写完就备份」。
                self.assertTrue((source / 'reviews.sqlite3-wal').exists())
                destination = root / 'backup'
                manifest = backup_output(source, destination)
                self.assertEqual(sorted(manifest['files']), ['reviews.sqlite3'])
                self.assertEqual([p.name for p in destination.iterdir() if p.name != 'backup-manifest.json'],
                                 ['reviews.sqlite3'])
                self.assertEqual(manifest['databases']['reviews.sqlite3'], {'reviews': 3})
                self.assertTrue(verify_backup(destination)['ok'])
            finally:
                connection.close()
        logger.info('WAL 副作用文件测试完成')

    def test_sidecar_of_non_database_file_is_kept(self):
        # /* ===== 步骤2：普通证据文件里出现同名后缀；数据源：临时目录；操作：1) 照常复制 ===== */
        logger.info('开始非数据库副作用文件测试')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'output'
            source.mkdir()
            (source / 'report-a-wal.json').write_text('{}', encoding='utf-8')
            destination = root / 'backup'
            manifest = backup_output(source, destination)
            # 2.1 只跳过数据库自己的 -wal，不误伤名字里带 wal 的证据文件。
            self.assertEqual(sorted(manifest['files']), ['report-a-wal.json'])
        logger.info('非数据库副作用文件测试完成')


if __name__ == '__main__':
    unittest.main()