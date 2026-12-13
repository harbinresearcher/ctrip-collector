"""图片采集传错文件时要说清楚，而不是甩解码器原文。"""
import json
import logging
import tempfile
import unittest
from pathlib import Path

from media import download_media

logger = logging.getLogger(__name__)


class DownloadMediaInputTests(unittest.TestCase):
    def test_object_snapshot_is_rejected_readably(self):
        # /* ===== 步骤1：把对象快照当评论 JSONL 传进来；数据源：缩进 JSON；操作：1) 可读提示 ===== */
        logger.info('开始错类型来源文件测试')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'sight-1-object.json'
            source.write_text(json.dumps({'kind': 'sight', 'resource_id': 1}, indent=2), encoding='utf-8')
            report = download_media(str(source), tmp, limit=3)
            # 1.1 关键：报告里不能出现 json 解码器原文。
            self.assertEqual(report['reason'], 'error')
            self.assertIn('评论 JSONL', report['error'])
            self.assertNotIn('Expecting', report['error'])
        logger.info('错类型来源文件测试完成')

    def test_valid_jsonl_without_images_is_accepted(self):
        # /* ===== 步骤2：合法 JSONL，评论没有图片；数据源：单行；操作：1) 正常结束 ===== */
        logger.info('开始合法 JSONL 测试')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'reviews.jsonl'
            line = json.dumps({'object_key': 'sight-1', 'data': {'commentId': 'c1'}}, ensure_ascii=False)
            source.write_text(line + '\n', encoding='utf-8')
            report = download_media(str(source), tmp, limit=3)
            self.assertEqual(report['error'], '')
            self.assertEqual(report['downloaded'], 0)
            self.assertEqual(report['reason'], 'source_exhausted')
        logger.info('合法 JSONL 测试完成')

    def test_wrong_image_field_types_are_readable(self):
        # /* ===== 步骤3：images 写成字符串/数字数组；数据源：单行 JSONL；操作：1) 可读提示 2) 不出现 AttributeError ===== */
        logger.info('开始图片字段类型测试')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'reviews.jsonl'
            for images in ('abc', [1, 2], [{'imageSrcUrl': 5}]):
                with self.subTest(images=images):
                    line = json.dumps({'object_key': 'sight-1',
                                       'data': {'commentId': 'c1', 'images': images}}, ensure_ascii=False)
                    source.write_text(line + '\n', encoding='utf-8')
                    report = download_media(str(source), tmp, limit=3, fetch=lambda url: b'')
                    self.assertEqual(report['reason'], 'error')
                    # 3.1 关键：不能把 'str'/'int' object has no attribute ... 写进报告。
                    self.assertNotIn('attribute', report['error'])
                    self.assertIn('评论', report['error'])
        logger.info('图片字段类型测试完成')


if __name__ == '__main__':
    unittest.main()