"""备份清单结构不对时不能「核对通过」。"""
import json
import logging
import tempfile
import unittest
from pathlib import Path

from backup_data import backup_output, verify_backup

logger = logging.getLogger(__name__)


class VerifyManifestTests(unittest.TestCase):
    def _folder(self, tmp, manifest):
        folder = Path(tmp)
        (folder / 'backup-manifest.json').write_text(
            manifest if isinstance(manifest, str) else json.dumps(manifest), encoding='utf-8')
        (folder / 'a.json').write_text('{}', encoding='utf-8')
        return folder

    def test_non_object_manifest_is_rejected(self):
        # /* ===== 步骤1：清单是数组；数据源：临时目录；操作：1) ValueError，不是 AttributeError ===== */
        logger.info('开始数组清单测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp, [])
            with self.assertRaises(ValueError) as caught:
                verify_backup(folder)
            self.assertIn('应为 JSON 对象', str(caught.exception))
        logger.info('数组清单测试完成')

    def test_empty_list_sections_are_rejected(self):
        # /* ===== 步骤2：files 是空数组；数据源：同构造；操作：1) 不能被 `or {}` 吞掉 ===== */
        logger.info('开始空数组段落测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp, {'files': []})
            with self.assertRaises(ValueError) as caught:
                verify_backup(folder)
            self.assertIn('files', str(caught.exception))
        logger.info('空数组段落测试完成')

    def test_entry_without_digest_is_a_problem(self):
        # /* ===== 步骤3：条目缺摘要；数据源：同构造；操作：1) ok=false 且指出条目 ===== */
        logger.info('开始缺摘要条目测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp, {'files': {'a.json': {'bytes': 2}}})
            result = verify_backup(folder)
            self.assertFalse(result['ok'])
            self.assertTrue(any('a.json' in item and '摘要' in item for item in result['problems']))
        logger.info('缺摘要条目测试完成')

    def test_broken_json_is_reported_readably(self):
        # /* ===== 步骤4：清单坏 JSON；数据源：同构造；操作：1) 提示指向清单文件 ===== */
        logger.info('开始坏清单测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp, '{"files": ')
            with self.assertRaises(ValueError) as caught:
                verify_backup(folder)
            self.assertIn('备份清单无法解析', str(caught.exception))
        logger.info('坏清单测试完成')

    def test_real_backup_still_verifies(self):
        # /* ===== 步骤5：正常备份；数据源：同构造；操作：1) 仍然 ok ===== */
        logger.info('开始正常备份回归测试')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'out'
            source.mkdir()
            (source / 'a.json').write_text('{}', encoding='utf-8')
            destination = Path(tmp) / 'bk'
            backup_output(source, destination)
            self.assertTrue(verify_backup(destination)['ok'])
        logger.info('正常备份回归测试完成')

    def test_tampered_file_is_detected(self):
        # /* ===== 步骤6：备份后改动文件；数据源：真实备份目录；操作：1) 报摘要不符 ===== */
        logger.info('开始篡改检出测试')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'out'
            source.mkdir()
            (source / 'a.json').write_text('{}', encoding='utf-8')
            destination = Path(tmp) / 'bk'
            backup_output(source, destination)
            (destination / 'a.json').write_text('{"tampered": 1}', encoding='utf-8')
            result = verify_backup(destination)
            # 6.1 核对工具的核心职责就是发现这种改动；漏掉等于谎报备份可用。
            self.assertFalse(result['ok'])
            self.assertTrue(any('a.json' in item and '摘要不符' in item for item in result['problems']))
        logger.info('篡改检出测试完成')

    def test_missing_file_is_detected(self):
        # /* ===== 步骤7：备份后删掉文件；数据源：同构造；操作：1) 报缺失 ===== */
        logger.info('开始缺失检出测试')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'out'
            source.mkdir()
            (source / 'a.json').write_text('{}', encoding='utf-8')
            destination = Path(tmp) / 'bk'
            backup_output(source, destination)
            (destination / 'a.json').unlink()
            result = verify_backup(destination)
            self.assertFalse(result['ok'])
            self.assertTrue(any('a.json' in item and '缺失' in item for item in result['problems']))
        logger.info('缺失检出测试完成')


if __name__ == '__main__':
    unittest.main()