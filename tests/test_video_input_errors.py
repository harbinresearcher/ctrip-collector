"""视频采集失败时要说明原因，不能只写异常类型名。"""
import json
import logging
import tempfile
import unittest
from pathlib import Path

from video_media import download_videos

logger = logging.getLogger(__name__)


def source(folder, row):
    path = Path(folder) / 'reviews.jsonl'
    path.write_text(json.dumps(row, ensure_ascii=False) + '\n', encoding='utf-8')
    return str(path)


class DownloadVideoErrorTests(unittest.TestCase):
    def test_error_carries_the_reason(self):
        # /* ===== 步骤1：视频字段/地址不合规；数据源：单行 JSONL；操作：1) 报错带说明 ===== */
        logger.info('开始视频错误说明测试')
        cases = (
            ('videos 是字符串', {'object_key': 'sight-1', 'data': {'commentId': 'c1', 'videos': 'abc'}}),
            ('playUrl 是数字', {'object_key': 'sight-1', 'data': {'commentId': 'c1', 'videos': [{'playUrl': 5}]}}),
            ('playUrl 非携程域名', {'object_key': 'sight-1',
                                    'data': {'commentId': 'c1', 'videos': [{'playUrl': 'http://x/a.mp4'}]}}),
        )
        with tempfile.TemporaryDirectory() as tmp:
            for label, row in cases:
                with self.subTest(case=label):
                    report = download_videos(source(tmp, row), tmp, limit=2)
                    self.assertEqual(report['reason'], 'error')
                    # 1.1 关键：不能只写「视频采集失败：ValueError」，要带原始说明。
                    # 1.2 报错不能以异常类型名结尾（中文原因本身可能更短）。
                    self.assertFalse(
                        report['error'].strip().endswith(
                            ('ValueError', 'TypeError', 'KeyError', 'OSError', 'HTTPException')),
                        report['error'])
        logger.info('视频错误说明测试完成')

    def test_empty_play_url_is_skipped(self):
        # /* ===== 步骤2：playUrl 为空；数据源：同构造；操作：1) 跳过而不是报错 ===== */
        logger.info('开始空地址跳过测试')
        with tempfile.TemporaryDirectory() as tmp:
            row = {'object_key': 'sight-1', 'data': {'commentId': 'c1', 'videos': [{'playUrl': ''}]}}
            report = download_videos(source(tmp, row), tmp, limit=2)
            self.assertEqual(report['error'], '')
            self.assertEqual(report['reason'], 'source_exhausted')
        logger.info('空地址跳过测试完成')


if __name__ == '__main__':
    unittest.main()