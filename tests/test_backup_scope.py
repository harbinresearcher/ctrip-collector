"""备份校验的路径范围：清单、文件、数据库三类越界都必须在读取前挡住。

只读校验；不修改备份内容。越界条目不进入摘要计算或 SQLite 读取。
"""
import json
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import backup_data
from backup_data import backup_output, file_sha256, stays_inside, path_problem, verify_backup

logger = logging.getLogger(__name__)


def make_backup(root):
    """造一份正常备份：一个普通文件 + 一个中文名文件 + 一个数据库。"""
    source = Path(root) / 'output'
    source.mkdir()
    (source / 'discovery-sight-1.json').write_text('{"objects": []}', encoding='utf-8')
    (source / '中文 证据.json').write_text('{"名称": "长白山"}', encoding='utf-8')
    connection = sqlite3.connect(source / 'reviews.sqlite3')
    connection.execute('CREATE TABLE reviews (id INTEGER PRIMARY KEY, text TEXT)')
    connection.execute("INSERT INTO reviews (text) VALUES ('a')")
    connection.commit()
    connection.close()
    destination = Path(root) / 'backup'
    backup_output(source, destination)
    return destination


class PathScopeUnitTests(unittest.TestCase):
    def test_path_problem_rejects_escapes(self):
        # /* ===== 步骤1：条目路径判定；数据源：各类非法键；操作：1) 越界/绝对/反斜杠/空字符全拒 ===== */
        logger.info('开始路径判定用例')
        for name in ('../outside.txt', 'a/../b.txt', '/etc/passwd', 'C:/Windows/win.ini',
                     'a\\b.txt', 'a\x00b', '', '   ', None, 12):
            with self.subTest(name=name):
                self.assertIsNotNone(path_problem(name))
        # 1.1 正常相对路径（含中文与子目录）必须放行：现有生成器就是这种格式。
        for name in ('reviews.sqlite3', '中文 证据.json', 'sub/目录/file.json'):
            with self.subTest(name=name):
                self.assertIsNone(path_problem(name))
        logger.info('路径判定用例完成')

    def test_stays_inside_detects_outside_and_broken_links(self):
        # /* ===== 步骤2：边界判定；数据源：目录内/外与循环链接；操作：1) 只认目录内 ===== */
        logger.info('开始边界判定用例')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'inside.txt').write_text('x', encoding='utf-8')
            outside = root.parent / 'outside-scope.txt'
            outside.write_text('x', encoding='utf-8')
            self.assertTrue(stays_inside(root, root / 'inside.txt'))
            self.assertFalse(stays_inside(root, root / '..' / 'outside-scope.txt'))
            # 2.1 resolve 抛 RuntimeError（循环链接）也按「不在目录内」处理。
            with patch.object(Path, 'resolve', side_effect=RuntimeError('循环链接')):
                self.assertFalse(stays_inside(root, root / 'inside.txt'))
        logger.info('边界判定用例完成')


class VerifyScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.destination = make_backup(self.root)
        # CI 上临时目录可能经 8.3 短名或符号链接解析：比较前统一取解析后的绝对路径。
        self.root_resolved = self.destination.resolve()

    def tearDown(self):
        self.tmp.cleanup()

    def test_normal_backup_with_chinese_name_passes(self):
        # /* ===== 步骤3：正常备份；数据源：含中文文件名与数据库；操作：1) ok=true 2) 计数正确 ===== */
        logger.info('开始正常备份回归用例')
        result = verify_backup(self.destination)
        self.assertTrue(result['ok'], result['problems'])
        self.assertEqual(result['files'], 3)
        self.assertEqual(result['databases'], 1)
        logger.info('正常备份回归用例完成')

    def test_file_entry_escaping_directory_is_not_read(self):
        # /* ===== 步骤4：文件条目越界；数据源：../ 与绝对路径；操作：1) 报错 2) 不计算该条摘要 ===== */
        logger.info('开始文件越界用例')
        outside = self.root / 'outside.txt'
        outside.write_text('机密内容', encoding='utf-8')
        manifest = json.loads((self.destination / 'backup-manifest.json').read_text(encoding='utf-8'))
        manifest['files']['../outside.txt'] = {'bytes': 12, 'sha256': '0' * 64}
        manifest['files']['C:/Windows/win.ini'] = {'bytes': 12, 'sha256': '0' * 64}
        (self.destination / 'backup-manifest.json').write_text(
            json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
        real = backup_data.file_sha256
        seen = []

        def spy(path):
            seen.append(Path(path).name)
            # 4.1 正常条目照旧核对；只要出现目录外的文件就说明范围检查失效。
            self.assertTrue(Path(path).resolve().is_relative_to(self.root_resolved), path)
            return real(path)

        with patch('backup_data.file_sha256', side_effect=spy):
            result = verify_backup(self.destination)
        self.assertFalse(result['ok'])
        joined = '\n'.join(result['problems'])
        self.assertIn('../outside.txt: 包含空段或上级跳转', joined)
        self.assertIn('C:/Windows/win.ini: 包含盘符', joined)
        self.assertNotIn('outside.txt', seen)
        logger.info('文件越界用例完成')

    def test_database_entry_escaping_directory_is_not_opened(self):
        # /* ===== 步骤5：数据库条目越界；数据源：../ 指向外部 sqlite；操作：1) 不连库 ===== */
        logger.info('开始数据库越界用例')
        manifest = json.loads((self.destination / 'backup-manifest.json').read_text(encoding='utf-8'))
        manifest['databases']['../outside.sqlite3'] = {'reviews': 1}
        (self.destination / 'backup-manifest.json').write_text(
            json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
        real = backup_data.table_counts
        opened = []

        def spy(path):
            opened.append(Path(path).name)
            self.assertTrue(Path(path).resolve().is_relative_to(self.root_resolved), path)
            return real(path)

        with patch('backup_data.table_counts', side_effect=spy):
            result = verify_backup(self.destination)
        self.assertFalse(result['ok'])
        self.assertIn('../outside.sqlite3: 包含空段或上级跳转', '\n'.join(result['problems']))
        self.assertNotIn('outside.sqlite3', opened)
        logger.info('数据库越界用例完成')

    def test_manifest_pointing_outside_is_not_read(self):
        # /* ===== 步骤6：清单本身越界；数据源：解析到目录外的清单；操作：1) 不 read_text ===== */
        logger.info('开始清单越界用例')
        outside = self.root / 'outside-manifest.json'
        outside.write_text('{"files": {}, "databases": {}}', encoding='utf-8')
        real_resolve = Path.resolve

        def fake_resolve(path, *args, **kwargs):
            if path.name == 'backup-manifest.json':
                return outside
            return real_resolve(path, *args, **kwargs)

        with patch.object(Path, 'resolve', fake_resolve), \
                patch.object(Path, 'read_text', side_effect=AssertionError('不该读取越界清单')):
            with self.assertRaises(ValueError) as caught:
                verify_backup(self.destination)
        self.assertIn('备份清单指向备份目录之外', str(caught.exception))
        # 6.1 报错里不能带本机绝对路径。
        self.assertNotIn(str(self.destination), str(caught.exception))
        logger.info('清单越界用例完成')

    def test_error_messages_do_not_leak_absolute_paths(self):
        # /* ===== 步骤7：错误文本脱敏；数据源：越界条目；操作：1) 只出现清单里的相对名 ===== */
        logger.info('开始错误脱敏用例')
        manifest = json.loads((self.destination / 'backup-manifest.json').read_text(encoding='utf-8'))
        manifest['files']['../老师电脑/x.txt'] = {'bytes': 1, 'sha256': '0' * 64}
        (self.destination / 'backup-manifest.json').write_text(
            json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
        result = verify_backup(self.destination)
        joined = '\n'.join(result['problems'])
        self.assertIn('../老师电脑/x.txt: 包含空段或上级跳转', joined)
        self.assertNotIn(str(self.destination), joined)
        self.assertNotIn(str(self.root), joined)
        logger.info('错误脱敏用例完成')


if __name__ == '__main__':
    unittest.main()