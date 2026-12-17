"""交付目录选择：按版本号数字比较，避免把 0.9 当成比 0.10 新；摘要分块读，不整文件载入。"""
import hashlib
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import package_release
from package_release import CHUNK_BYTES, file_sha256, latest_release

logger = logging.getLogger(__name__)


class PackageReleaseTests(unittest.TestCase):
    def test_picks_numeric_max_not_lexicographic(self):
        # /* ===== 步骤1：核对编号顺序；数据源：多个交付目录；操作：1) 建 0.9 与 0.10 2) 取 0.10 ===== */
        logger.info('开始交付目录顺序测试')
        with tempfile.TemporaryDirectory() as folder:
            for name in ('携程采集测试版-0.9', '携程采集测试版-0.10', '携程采集测试版-0.20'):
                (Path(folder) / name).mkdir()
            self.assertEqual(latest_release(folder), '携程采集测试版-0.20')
            # 1.1 去掉编号目录后才能看出 0.10 大于 0.9，不按字符串比较。
            (Path(folder) / '携程采集测试版-0.20').rmdir()
            self.assertEqual(latest_release(folder), '携程采集测试版-0.10')
        logger.info('交付目录顺序测试完成')

    def test_ignores_unversioned_and_files(self):
        # /* ===== 步骤2：排除干扰项；数据源：无编号目录与同名文件；操作：1) 只认编号目录 ===== */
        logger.info('开始交付目录过滤测试')
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / '携程采集测试版').mkdir()
            (Path(folder) / '携程采集测试版-0.3.zip').write_bytes(b'zip')
            (Path(folder) / '携程采集测试版-0.4').mkdir()
            self.assertEqual(latest_release(folder), '携程采集测试版-0.4')
        logger.info('交付目录过滤测试完成')

    def test_missing_outputs_is_a_clear_error(self):
        # /* ===== 步骤3：核对空目录；数据源：不存在或没有编号目录；操作：1) 抛出可读错误 ===== */
        logger.info('开始交付目录缺失测试')
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError) as caught:
                latest_release(Path(folder) / 'missing')
            self.assertIn('没有', str(caught.exception))
            with self.assertRaises(ValueError):
                latest_release(folder)
        logger.info('交付目录缺失测试完成')


class ChunkedDigestTests(unittest.TestCase):
    def test_digest_matches_stdlib_for_empty_chinese_and_multichunk(self):
        # /* ===== 步骤1：三种文件；数据源：空文件、中文路径、跨分块二进制；操作：1) 与标准库对照 ===== */
        logger.info('开始分块摘要对照测试')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            empty = root / '空文件.bin'
            empty.write_bytes(b'')
            text = root / '中文 路径 文件.json'
            text.write_bytes('{"名称": "长白山"}'.encode('utf-8'))
            # 1.1 2.5 个分块，末块不足一整块。
            big = root / 'big.bin'
            payload = bytes(range(256)) * (CHUNK_BYTES * 5 // 512) + b'tail-bytes'
            big.write_bytes(payload)
            self.assertGreater(len(payload), CHUNK_BYTES * 2)
            for path, data in ((empty, b''), (text, text.read_bytes()), (big, payload)):
                with self.subTest(path=path.name):
                    self.assertEqual(file_sha256(path), hashlib.sha256(data).hexdigest())
        logger.info('分块摘要对照测试完成')

    def test_digest_never_reads_whole_file(self):
        # /* ===== 步骤2：禁止整文件读取；数据源：较大文件；操作：1) 把 read_bytes 变成炸弹 ===== */
        logger.info('开始禁止整文件读取测试')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'payload.bin'
            payload = b'x' * (CHUNK_BYTES * 3 + 7)
            path.write_bytes(payload)
            with patch.object(Path, 'read_bytes', side_effect=AssertionError('不允许整文件读取')):
                self.assertEqual(file_sha256(path), hashlib.sha256(payload).hexdigest())
        logger.info('禁止整文件读取测试完成')

    def test_chunk_size_is_one_mebibyte(self):
        # /* ===== 步骤3：每次读取上限固定为 1 MiB，供 PR 说明引用 ===== */
        logger.info('开始分块大小测试')
        self.assertEqual(CHUNK_BYTES, 1024 * 1024)
        logger.info('分块大小测试完成')


class MainManifestTests(unittest.TestCase):
    def test_manifest_and_zip_keep_relative_paths_and_layout(self):
        # /* ===== 步骤4：整条打包流程；数据源：伪造 outputs 目录；操作：1) 跑 main() 2) 核对清单与 ZIP ===== */
        logger.info('开始打包流程测试')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fake_script = root / 'a' / 'b' / 'package_release.py'
            fake_script.parent.mkdir(parents=True)
            release = root / 'outputs' / '携程采集测试版-0.2'
            (release / 'CtripCollector').mkdir(parents=True)
            executable = release / 'CtripCollector' / 'CtripCollector.exe'
            executable.write_bytes(b'MZ' + b'\x00' * (CHUNK_BYTES * 2))
            (release / '说明 文档.md').write_text('交付说明', encoding='utf-8')
            (release / '空.txt').write_bytes(b'')
            cache = release / '__pycache__'
            cache.mkdir()
            (cache / 'skip.pyc').write_bytes(b'skip')
            # 4.1 上一版遗留清单不能进入新清单。
            (release / 'SHA256SUMS.json').write_text('{}', encoding='utf-8')
            with patch.object(package_release, '__file__', str(fake_script)), \
                    patch.object(Path, 'read_bytes', side_effect=AssertionError('不允许整文件读取')):
                package_release.main()
            manifest = json.loads((release / 'SHA256SUMS.json').read_text(encoding='utf-8'))
            # 4.2 相对路径用 POSIX 分隔符，跳过缓存与旧清单。
            self.assertEqual(sorted(manifest), ['CtripCollector/CtripCollector.exe', '空.txt', '说明 文档.md'])
            self.assertEqual(manifest['CtripCollector/CtripCollector.exe'],
                             hashlib.sha256(executable.read_bytes()).hexdigest())
            archive = root / 'outputs' / '携程采集测试版-0.2.zip'
            with ZipFile(archive) as package:
                names = set(package.namelist())
            self.assertIn('携程采集测试版-0.2/CtripCollector/CtripCollector.exe', names)
            self.assertIn('携程采集测试版-0.2/SHA256SUMS.json', names)
        logger.info('打包流程测试完成')


if __name__ == '__main__':
    unittest.main()
