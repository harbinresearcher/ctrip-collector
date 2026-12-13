"""结果文件下载：短名输出目录不能用，越界文件仍要拒。"""
import ctypes
import logging
import tempfile
import unittest
from pathlib import Path

from workbench_result_files import open_output_file

logger = logging.getLogger(__name__)


def short_name(path):
    buffer = ctypes.create_unicode_buffer(1024)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, 1024)
    return buffer.value if length else ''


class ResultFilePathTests(unittest.TestCase):
    def test_short_name_output_can_download(self):
        # /* ===== 步骤1：输出目录带 8.3 短名；数据源：临时目录及其短名别名；操作：1) 能打开 2) 内容正确 ===== */
        logger.info('开始短名下载测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'x.csv').write_text('a,b\n1,2\n', encoding='utf-8')
            alias = short_name(folder)
            if not alias or alias.lower() == str(folder).lower():
                self.skipTest('本机没有可用的 8.3 短名')
            # 1.1 原实现要求 resolved == path.absolute()，短名目录下必然不成立，下载全被拒。
            with open_output_file(Path(alias), Path(alias) / 'x.csv') as stream:
                self.assertIn(b'1,2', stream.read())
        logger.info('短名下载测试完成')

    def test_outside_file_is_still_rejected(self):
        # /* ===== 步骤2：文件在输出目录之外；数据源：相邻目录；操作：1) 拒绝 ===== */
        logger.info('开始越界还是拒绝测试')
        with tempfile.TemporaryDirectory() as outer:
            root = Path(outer) / 'data'
            root.mkdir()
            (root / 'ok.csv').write_text('x', encoding='utf-8')
            outside = Path(outer) / 'outside.csv'
            outside.write_text('x', encoding='utf-8')
            with self.assertRaises(ValueError) as caught:
                open_output_file(root, outside)
            self.assertIn('不在输出目录内', str(caught.exception))
            # 2.1 正常的仍在目录内的文件不受影响。
            with open_output_file(root, root / 'ok.csv') as stream:
                self.assertEqual(stream.read(), b'x')
        logger.info('越界还是拒绝测试完成')


if __name__ == '__main__':
    unittest.main()