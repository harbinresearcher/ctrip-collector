"""图片下载的尺寸/格式上限与预算边界（media.py）。

变异测试发现：把 fetch_image 的 20MB 上限、download_media 的像素上限、或
`len(seen) >= limit` 的预算边界放松，全量 1438 项都不会红。
"""
import io
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import media
from media import MAX_BYTES, download_media, fetch_image

logger = logging.getLogger(__name__)
URL = 'https://dimg04.c-ctrip.com/images/example.jpg'
URL2 = 'https://dimg04.c-ctrip.com/images/second.jpg'


def png_bytes(width=4, height=4, color=(10, 20, 30)):
    buffer = io.BytesIO()
    Image.new('RGB', (width, height), color).save(buffer, format='PNG')
    return buffer.getvalue()


def write_source(folder, *comments):
    path = Path(folder) / 'comments.jsonl'
    lines = [json.dumps({'object_key': 'sight-1',
                         'data': {'commentId': index, 'images': [{'imageSrcUrl': url}]}})
             for index, url in enumerate(comments, 1)]
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return path


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self, size=-1):
        return self.payload if size < 0 else self.payload[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def open(self, url, timeout=None):
        self.calls.append(url)
        return FakeResponse(self.payload)


class FetchImageLimitTests(unittest.TestCase):
    def test_payload_at_limit_is_returned(self):
        # /* ===== 步骤1：正好等于上限；数据源：假响应；操作：1) 返回正文 ===== */
        logger.info('开始正文达标用例')
        opener = FakeOpener(b'x' * 16)
        with patch.object(media, 'MAX_BYTES', 16), patch.object(media, 'build_opener', lambda *a: opener):
            self.assertEqual(fetch_image(URL), b'x' * 16)
        self.assertEqual(opener.calls, [URL])
        logger.info('正文达标用例完成')

    def test_payload_over_limit_is_refused(self):
        # /* ===== 步骤2：超一字节；数据源：假响应 17 字节；操作：1) 报 20MB 限制 ===== */
        logger.info('开始正文超限用例')
        opener = FakeOpener(b'x' * 17)
        with patch.object(media, 'MAX_BYTES', 16), patch.object(media, 'build_opener', lambda *a: opener):
            with self.assertRaisesRegex(ValueError, '图片超过20MB限制'):
                fetch_image(URL)
        logger.info('正文超限用例完成')
        self.assertEqual(MAX_BYTES, 20 * 1024 * 1024)


class DownloadLimitTests(unittest.TestCase):
    def test_unsupported_format_is_refused(self):
        # /* ===== 步骤3：不支持的格式；数据源：BMP 字节；操作：1) 记为 error 2) 不落盘 ===== */
        logger.info('开始格式上限用例')
        buffer = io.BytesIO()
        Image.new('RGB', (4, 4), 'red').save(buffer, format='BMP')
        with tempfile.TemporaryDirectory() as folder:
            source = write_source(folder, URL)
            report = download_media(source, Path(folder) / 'out', 1,
                                    fetch=lambda _: buffer.getvalue(), delay=0)
        self.assertEqual(report['reason'], 'error')
        self.assertIn('图片格式或像素数量未支持', report['error'])
        self.assertEqual(report['downloaded'], 0)
        logger.info('格式上限用例完成')

    def test_too_many_pixels_is_refused(self):
        # /* ===== 步骤4：像素超限；数据源：10000×5001 的 1 位 PNG；操作：1) 记为 error 2) 不落盘 ===== */
        logger.info('开始像素上限用例')
        buffer = io.BytesIO()
        Image.new('1', (10000, 5001), 0).save(buffer, format='PNG')
        payload = buffer.getvalue()
        with tempfile.TemporaryDirectory() as folder:
            source = write_source(folder, URL)
            report = download_media(source, Path(folder) / 'out', 1,
                                    fetch=lambda _: payload, delay=0)
        self.assertEqual(report['reason'], 'error')
        self.assertIn('图片格式或像素数量未支持', report['error'])
        self.assertEqual(report['downloaded'], 0)
        logger.info('像素上限用例完成')

    def test_image_budget_is_counted_by_distinct_urls(self):
        # /* ===== 步骤5：预算边界；数据源：两个不同 URL、limit=1；操作：1) 只下 1 张 2) 报预算到点 ===== */
        logger.info('开始预算边界用例')
        payload = png_bytes()
        with tempfile.TemporaryDirectory() as folder:
            source = write_source(folder, URL, URL2)
            report = download_media(source, Path(folder) / 'out', 1,
                                    fetch=lambda _: payload, delay=0)
        self.assertEqual(report['downloaded'], 1)
        self.assertEqual(report['reused'], 0)
        self.assertEqual(report['reason'], 'image_budget_reached')
        logger.info('预算边界用例完成')

    def test_duplicate_url_does_not_consume_budget(self):
        # /* ===== 步骤6：重复 URL 不占预算；数据源：同一 URL 两次、limit=1；操作：1) 下 1 张 2) 不报预算到点 ===== */
        logger.info('开始重复 URL 用例')
        payload = png_bytes()
        with tempfile.TemporaryDirectory() as folder:
            source = write_source(folder, URL, URL)
            report = download_media(source, Path(folder) / 'out', 1,
                                    fetch=lambda _: payload, delay=0)
        self.assertEqual(report['downloaded'], 1)
        self.assertEqual(report['reason'], 'source_exhausted')
        logger.info('重复 URL 用例完成')


if __name__ == '__main__':
    unittest.main()