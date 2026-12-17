"""输出目录备份：数据库走 VACUUM INTO，其余证据原样复制，清单可复核。"""
import hashlib
import json
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import backup_data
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


class VerifyBackupDamagedDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.destination = self.root / 'backup'
        self.destination.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write_database(self, name, rows):
        path = self.destination / name
        connection = sqlite3.connect(path)
        connection.execute('CREATE TABLE reviews (id INTEGER PRIMARY KEY, text TEXT)')
        connection.executemany('INSERT INTO reviews (text) VALUES (?)', [(row,) for row in rows])
        connection.commit()
        connection.close()
        return path

    def write_manifest(self, databases):
        (self.destination / 'backup-manifest.json').write_text(
            json.dumps({'files': {}, 'databases': databases}, ensure_ascii=False), encoding='utf-8')

    def test_damaged_database_reports_and_keeps_checking(self):
        # /* ===== 步骤5：一坏一差；数据源：两个库 + 清单；操作：1) 一次返回两类问题 ===== */
        logger.info('开始损坏库续查测试')
        damaged = self.destination / 'reviews.sqlite3'
        damaged.write_bytes(b'this is not a sqlite database at all')
        mismatch = self.write_database('network.sqlite3', ['a', 'b'])
        self.write_manifest({'reviews.sqlite3': {'reviews': 3}, 'network.sqlite3': {'reviews': 3}})
        before_damaged = damaged.read_bytes()
        before_mismatch = mismatch.read_bytes()

        result = verify_backup(self.destination)

        # 5.1 损坏库这一条必须出现，且后续库的行数不符也不能被跳过。
        self.assertFalse(result['ok'])
        self.assertEqual(result['databases'], 2)
        self.assertEqual(len(result['problems']), 2, result['problems'])
        self.assertIn('reviews.sqlite3: 无法读取', result['problems'][0])
        self.assertIn('network.sqlite3: 行数不符', result['problems'][1])
        # 5.2 校验只读：两个库的字节都不变。
        self.assertEqual(damaged.read_bytes(), before_damaged)
        self.assertEqual(mismatch.read_bytes(), before_mismatch)
        logger.info('损坏库续查测试完成')

    def test_healthy_databases_still_pass(self):
        # /* ===== 步骤6：回归；数据源：两个正常库；操作：1) ok=true 且无问题项 ===== */
        logger.info('开始正常库回归测试')
        self.write_database('reviews.sqlite3', ['a'])
        self.write_database('network.sqlite3', ['a', 'b'])
        self.write_manifest({'reviews.sqlite3': {'reviews': 1}, 'network.sqlite3': {'reviews': 2}})
        result = verify_backup(self.destination)
        self.assertTrue(result['ok'], result['problems'])
        self.assertEqual(result['problems'], [])
        logger.info('正常库回归测试完成')

    def test_file_read_errors_do_not_stop_verification(self):
        # /* ===== 步骤7：三类问题一次报全；数据源：3 个文件 + 1 个库；操作：1) 逐个容忍 OSError ===== */
        logger.info('开始文件读取失败续查测试')
        denied = self.destination / 'denied.txt'
        denied.write_text('secret', encoding='utf-8')
        vanished = self.destination / 'vanished.txt'
        vanished.write_text('gone', encoding='utf-8')
        changed = self.destination / 'changed.txt'
        changed.write_text('tampered', encoding='utf-8')
        healthy = self.destination / 'healthy.txt'
        healthy.write_text('ok', encoding='utf-8')
        self.write_database('network.sqlite3', ['a', 'b'])
        digest = lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest()  # noqa: E731
        (self.destination / 'backup-manifest.json').write_text(json.dumps({
            'files': {
                'denied.txt': {'bytes': denied.stat().st_size, 'sha256': digest(denied)},
                'vanished.txt': {'bytes': vanished.stat().st_size, 'sha256': digest(vanished)},
                # 7.1 清单里记的是原内容摘要，文件已被改动。
                'changed.txt': {'bytes': 4, 'sha256': digest(healthy)},
                'healthy.txt': {'bytes': healthy.stat().st_size, 'sha256': digest(healthy)},
            },
            'databases': {'network.sqlite3': {'reviews': 3}},
        }, ensure_ascii=False), encoding='utf-8')

        real = backup_data.file_sha256

        def flaky(path):
            name = Path(path).name
            if name == 'denied.txt':
                raise PermissionError(13, 'Permission denied')
            if name == 'vanished.txt':
                raise FileNotFoundError(2, 'No such file or directory')
            return real(path)

        before = {path.name: path.read_bytes() for path in
                  (denied, vanished, changed, healthy)}
        with patch('backup_data.file_sha256', side_effect=flaky):
            result = verify_backup(self.destination)

        # 7.2 四类问题一次拿到：不可读、缺失、摘要不符、库行数不符；健康的文件不算问题。
        self.assertFalse(result['ok'])
        self.assertEqual(len(result['problems']), 4, result['problems'])
        joined = '\n'.join(result['problems'])
        self.assertIn('denied.txt: 无法读取', joined)
        self.assertIn('vanished.txt: 无法读取', joined)
        self.assertIn('changed.txt: 摘要不符', joined)
        self.assertIn('network.sqlite3: 行数不符', joined)
        self.assertNotIn('healthy.txt', joined)
        # 7.3 校验只读：文件内容一字不变。
        for path in (denied, vanished, changed, healthy):
            self.assertEqual(path.read_bytes(), before[path.name])
        logger.info('文件读取失败续查测试完成')

    def test_error_messages_do_not_leak_absolute_paths(self):
        # /* ===== 步骤8：报告脱敏；数据源：带绝对路径的 OSError；操作：1) 只留相对名与原因 ===== */
        logger.info('开始错误信息脱敏测试')
        secret_folder = self.root / '老师电脑-明文目录'
        secret_folder.mkdir()
        target = secret_folder / 'first.txt'
        target.write_text('x', encoding='utf-8')
        # 8.1 目录与文件名都在根目录之外，只有清单里的相对名才允许出现在报告里。
        self.write_manifest({})
        (self.destination / 'first.txt').write_text('x', encoding='utf-8')
        (self.destination / 'backup-manifest.json').write_text(json.dumps({
            'files': {'first.txt': {'bytes': 1, 'sha256': '0' * 64}},
            'databases': {},
        }, ensure_ascii=False), encoding='utf-8')

        def denied(path):
            # 8.2 真实异常会带 filename：PermissionError(13, 'Permission denied', 绝对路径)。
            raise PermissionError(13, 'Permission denied', str(target))

        with patch('backup_data.file_sha256', side_effect=denied):
            result = verify_backup(self.destination)
        self.assertFalse(result['ok'])
        joined = '\n'.join(result['problems'])
        self.assertIn('first.txt: 无法读取', joined)
        self.assertIn('Permission denied', joined)
        # 8.3 绝对路径与目录名都不能泄露。
        self.assertNotIn('老师电脑-明文目录', joined)
        self.assertNotIn(str(self.destination), joined)
        self.assertNotIn(str(target), joined)
        logger.info('错误信息脱敏测试完成')


if __name__ == '__main__':
    unittest.main()
