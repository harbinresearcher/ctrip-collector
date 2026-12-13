"""导入受限响应：非对象记错、坏 JSON 不甩解码器原文。"""
import json
import logging
import tempfile
import unittest
from pathlib import Path

from capture_io import import_capture

logger = logging.getLogger(__name__)


class ImportCaptureInputTests(unittest.TestCase):
    def _import(self, content):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'capture.jsonl'
            source.write_text(content, encoding='utf-8')
            output = Path(tmp) / 'out'
            output.mkdir()
            return import_capture(str(source), str(output))

    def test_json_array_line_is_rejected_readably(self):
        # /* ===== 步骤1：JSONL 里出现数组；数据源：临时文件；操作：1) ValueError 而不是 AttributeError ===== */
        logger.info('开始数组行导入测试')
        # 1.1 原实现直接 record.get，抛的是 AttributeError('list' object has no attribute 'get')。
        with self.assertRaises(ValueError) as caught:
            self._import('[]\n')
        self.assertIn('不是受限响应格式', str(caught.exception))
        logger.info('数组行导入测试完成')

    def test_broken_json_line_is_readable(self):
        # /* ===== 步骤2：坏 JSON 行；数据源：同构造；操作：1) 提示指向文件格式 ===== */
        logger.info('开始坏 JSON 行测试')
        with self.assertRaises(ValueError) as caught:
            self._import('not json at all\n')
        self.assertIn('无法解析', str(caught.exception))
        logger.info('坏 JSON 行测试完成')

    def test_metadata_only_file_is_rejected_with_reason(self):
        # /* ===== 步骤3：只有元数据行；数据源：同构造；操作：1) 说明没有可导入响应 ===== */
        logger.info('开始仅有元数据测试')
        line = json.dumps({'schema': 1, 'kind': 'endpoint_metadata'})
        # 3.1 这是既有口径：只有元数据说明抓包没抓到点评响应，不能当成「导入 0 条」的成功。
        with self.assertRaises(ValueError) as caught:
            self._import(line + '\n')
        self.assertIn('没有可导入', str(caught.exception))
        logger.info('仅有元数据测试完成')


if __name__ == '__main__':
    unittest.main()