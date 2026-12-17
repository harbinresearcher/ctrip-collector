"""交付目录只读校验：正常目录、中文路径、混合异常、越界条目都必须一次报全且不改文件。"""
import hashlib
import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from verify_release import main, verify_release

logger = logging.getLogger(__name__)


def digest_of(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class VerifyReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.release = self.root / '携程采集测试版-0.3'
        (self.release / 'CtripCollector').mkdir(parents=True)
        (self.release / 'CtripCollector' / 'CtripCollector.exe').write_bytes(b'MZ fake exe')
        (self.release / '说明 文档.md').write_text('交付说明', encoding='utf-8')
        (self.release / '空.txt').write_bytes(b'')

    def tearDown(self):
        self.tmp.cleanup()

    def write_manifest(self, manifest):
        (self.release / 'SHA256SUMS.json').write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')

    def good_manifest(self):
        return {
            'CtripCollector/CtripCollector.exe': digest_of(self.release / 'CtripCollector' / 'CtripCollector.exe'),
            '说明 文档.md': digest_of(self.release / '说明 文档.md'),
            '空.txt': digest_of(self.release / '空.txt'),
        }

    def test_all_files_match(self):
        # /* ===== 步骤1：正常目录；数据源：三份文件含中文与空文件；操作：1) 全部通过 2) 计数正确 ===== */
        logger.info('开始正常目录校验测试')
        self.write_manifest(self.good_manifest())
        result = verify_release(self.release)
        self.assertTrue(result['ok'], result['problems'])
        self.assertEqual(result['checked'], 3)
        self.assertEqual(result['problems'], [])
        self.assertEqual(main([str(self.release)]), 0)
        logger.info('正常目录校验测试完成')

    def test_mixed_problems_reported_together(self):
        # /* ===== 步骤2：混合异常；数据源：缺失、摘要不符、非法摘要、越界条目 ===== */
        logger.info('开始混合异常测试')
        manifest = self.good_manifest()
        manifest['缺失的文件.json'] = '0' * 64
        manifest['说明 文档.md'] = '1' * 64
        manifest['空.txt'] = 'XYZ'
        manifest['../outside.txt'] = '2' * 64
        manifest['C:/Windows/win.ini'] = '3' * 64
        manifest['a\\b.txt'] = '4' * 64
        self.write_manifest(manifest)
        result = verify_release(self.release)
        self.assertFalse(result['ok'])
        joined = '\n'.join(result['problems'])
        # 2.1 一次报全，且越界条目在打开文件前就被拒绝。
        self.assertIn('缺失的文件.json: 缺失', joined)
        self.assertIn('说明 文档.md: 摘要不符', joined)
        self.assertIn('空.txt: 摘要格式不对', joined)
        self.assertIn('../outside.txt: 包含空段或上级跳转', joined)
        self.assertIn('C:/Windows/win.ini: 包含盘符', joined)
        self.assertIn('a\\b.txt: 使用了反斜杠', joined)
        self.assertEqual(result['checked'], 2)
        self.assertEqual(main([str(self.release)]), 1)
        logger.info('混合异常测试完成')

    def test_manifest_problems_are_rejected(self):
        # /* ===== 步骤3：清单本身的问题；数据源：缺清单、坏 JSON、非对象、空清单 ===== */
        logger.info('开始清单异常测试')
        (self.release / 'SHA256SUMS.json').unlink(missing_ok=True)
        self.assertIn('缺少 SHA256SUMS.json', verify_release(self.release)['problems'][0])
        (self.release / 'SHA256SUMS.json').write_text('{not json', encoding='utf-8')
        self.assertIn('无法解析', verify_release(self.release)['problems'][0])
        (self.release / 'SHA256SUMS.json').write_text('[]', encoding='utf-8')
        self.assertIn('格式不对', verify_release(self.release)['problems'][0])
        (self.release / 'SHA256SUMS.json').write_text('{}', encoding='utf-8')
        self.assertIn('清单为空', verify_release(self.release)['problems'][0])
        self.assertEqual(main([str(self.release)]), 1)
        logger.info('清单异常测试完成')

    def test_verification_does_not_change_files(self):
        # /* ===== 步骤4：只读性；数据源：正常清单；操作：1) 校验前后字节一致 ===== */
        logger.info('开始只读性测试')
        self.write_manifest(self.good_manifest())
        before = {path.name: path.read_bytes() for path in self.release.rglob('*') if path.is_file()}
        verify_release(self.release)
        after = {path.name: path.read_bytes() for path in self.release.rglob('*') if path.is_file()}
        self.assertEqual(before, after)
        logger.info('只读性测试完成')

    def test_link_pointing_outside_is_rejected(self):
        # /* ===== 步骤5：越界链接；数据源：目录内指向外部的符号链接；操作：1) 拒绝且不读取 ===== */
        logger.info('开始越界链接测试')
        outside = self.root / 'outside.txt'
        outside.write_text('秘密', encoding='utf-8')
        link = self.release / 'link.txt'
        try:
            os.symlink(outside, link, target_is_directory=False)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'当前账户无法创建符号链接：{exc}')
        self.write_manifest({'link.txt': digest_of(outside)})
        result = verify_release(self.release)
        self.assertFalse(result['ok'])
        self.assertIn('link.txt: 越界', result['problems'][0])
        self.assertEqual(result['checked'], 0)
        logger.info('越界链接测试完成')

    def test_directory_entry_is_not_a_regular_file(self):
        # /* ===== 步骤6：目录条目；数据源：清单指向目录；操作：1) 报缺失（只接受普通文件） ===== */
        logger.info('开始目录条目测试')
        self.write_manifest({'CtripCollector': '5' * 64})
        result = verify_release(self.release)
        self.assertFalse(result['ok'])
        self.assertIn('CtripCollector: 缺失', result['problems'][0])
        logger.info('目录条目测试完成')

    def test_resolved_path_outside_is_rejected_before_opening(self):
        # /* ===== 步骤7：解析后越界；数据源：把 resolve 指向目录外；操作：1) 不打开该文件 ===== */
        logger.info('开始解析后越界测试')
        outside = self.root / 'outside.txt'
        outside.write_text('秘密', encoding='utf-8')
        (self.release / 'link.txt').write_text('dummy', encoding='utf-8')
        self.write_manifest({'link.txt': digest_of(outside)})
        real_resolve = Path.resolve

        def fake_resolve(path, *args, **kwargs):
            if path.name == 'link.txt':
                return outside
            return real_resolve(path, *args, **kwargs)

        with patch.object(Path, 'resolve', fake_resolve), \
                patch('verify_release.file_sha256', side_effect=AssertionError('不该打开目录外文件')):
            result = verify_release(self.release)
        # 7.1 越界条目在读取之前就被拒绝，计数保持 0。
        self.assertFalse(result['ok'])
        self.assertIn('link.txt: 越界（指向目录外）', result['problems'][0])
        self.assertEqual(result['checked'], 0)
        logger.info('解析后越界测试完成')

    def test_nul_character_entry_is_rejected_and_rest_still_checked(self):
        # /* ===== 步骤8：空字符；数据源：键里带 NUL 的清单；操作：1) 拒绝该条 2) 继续核对后面的文件 ===== */
        logger.info('开始空字符测试')
        manifest = self.good_manifest()
        manifest['a\x00b'] = '0' * 64
        manifest['缺失的文件.json'] = '0' * 64
        self.write_manifest(manifest)
        result = verify_release(self.release)
        joined = '\n'.join(result['problems'])
        # 8.1 旧实现会把 ValueError: embedded null character 直接抛出来，后面的文件全不检查。
        self.assertFalse(result['ok'])
        self.assertIn('a\x00b: 包含空字符', joined)
        self.assertIn('缺失的文件.json: 缺失', joined)
        self.assertEqual(result['checked'], 3)
        logger.info('空字符测试完成')

    def test_path_value_error_is_reported_and_check_continues(self):
        # /* ===== 步骤9：resolve 抛 ValueError；数据源：打桩模拟非法路径；操作：1) 记问题 2) 后续照核 ===== */
        logger.info('开始路径 ValueError 测试')
        self.write_manifest(self.good_manifest())
        real_resolve = Path.resolve

        def flaky_resolve(path, *args, **kwargs):
            if path.name == '空.txt':
                raise ValueError('embedded null character in path')
            return real_resolve(path, *args, **kwargs)

        with patch.object(Path, 'resolve', flaky_resolve):
            result = verify_release(self.release)
        joined = '\n'.join(result['problems'])
        self.assertIn('空.txt: 无法读取（embedded null character in path）', joined)
        # 9.1 另外两个文件仍然核对过。
        self.assertEqual(result['checked'], 2)
        logger.info('路径 ValueError 测试完成')

    def test_manifest_pointing_outside_is_not_read(self):
        # /* ===== 步骤10：清单越界；数据源：SHA256SUMS.json 解析到目录外；操作：1) 不 read_text ===== */
        logger.info('开始清单越界测试')
        outside = self.root / 'outside-manifest.json'
        outside.write_text(json.dumps(self.good_manifest()), encoding='utf-8')
        self.write_manifest(self.good_manifest())
        real_resolve = Path.resolve

        def fake_resolve(path, *args, **kwargs):
            if path.name == 'SHA256SUMS.json':
                return outside
            return real_resolve(path, *args, **kwargs)

        with patch.object(Path, 'resolve', fake_resolve), \
                patch.object(Path, 'read_text', side_effect=AssertionError('不该读取目录外的清单')):
            result = verify_release(self.release)
        self.assertFalse(result['ok'])
        self.assertIn('SHA256SUMS.json: 越界（指向目录外）', result['problems'][0])
        logger.info('清单越界测试完成')


if __name__ == '__main__':
    unittest.main()
