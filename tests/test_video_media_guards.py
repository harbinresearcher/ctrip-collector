"""视频下载的地址后缀、预算上限、HTTP 响应与复用守卫（video_media.py）。

变异测试发现这五处校验删掉后全量 1444 项都不会红：
- validate_video_url 不再要求 .mp4 后缀
- download_videos 的 limit 上限 100000 放宽
- Content-Length 超过 MAX_VIDEO_BYTES 不再提前拒绝
- HTTP 状态码不再要求 200
- 复用已有文件时不再检查它是不是符号链接
"""
import io
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from video_media import MAX_VIDEO_BYTES, download_videos, validate_video_url

logger = logging.getLogger(__name__)
URL = 'https://video.c-ctrip.com/example.mp4'
MP4 = b'\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2' + b'\x00\x00\x00\x08mdat'


class Response(io.BytesIO):
    headers = {}
    status = 200


class Opener:
    def __init__(self, body=MP4, headers=None, status=200):
        self.body, self.headers, self.status, self.calls = body, headers or {}, status, 0

    def open(self, url, timeout):
        self.calls += 1
        response = Response(self.body)
        response.headers = self.headers
        response.status = self.status
        return response


def write_source(folder):
    source = Path(folder) / 'sight-123.jsonl'
    source.write_text(json.dumps({'object_key': 'sight-123',
                                  'data': {'commentId': 1, 'videos': [{'playUrl': URL}]}}) + '\n',
                      encoding='utf-8')
    return source


class VideoGuardTests(unittest.TestCase):
    def test_non_mp4_path_is_refused(self):
        # /* ===== 步骤1：后缀；数据源：非 mp4 地址；操作：1) 拒绝 ===== */
        logger.info('开始后缀用例')
        for bad in ('https://video.c-ctrip.com/a.m3u8', 'https://video.c-ctrip.com/a.mp4.html',
                    'https://video.c-ctrip.com/a', 'https://video.c-ctrip.com/a.MP4x'):
            with self.subTest(url=bad):
                with self.assertRaisesRegex(ValueError, '视频地址不属于已观察的携程 MP4 地址'):
                    validate_video_url(bad)
        self.assertEqual(validate_video_url('https://video.c-ctrip.com/a.MP4'),
                         'https://video.c-ctrip.com/a.MP4')
        logger.info('后缀用例完成')

    def test_limit_bounds(self):
        # /* ===== 步骤2：预算边界；数据源：0/100001/非整数；操作：1) 拒绝 2) 上限 100000 可用 ===== */
        logger.info('开始预算边界用例')
        with tempfile.TemporaryDirectory() as folder:
            source = write_source(folder)
            for bad in (0, 100001, -1, '5', 1.5, True):
                with self.subTest(limit=bad):
                    with self.assertRaisesRegex(ValueError, '视频数量上限须为1至100000'):
                        download_videos(source, folder, limit=bad)
            report = download_videos(source, folder, limit=100000, opener=Opener(), delay=0)
            self.assertEqual(report['downloaded'], 1)
        logger.info('预算边界用例完成')

    def test_content_length_over_limit_is_refused_early(self):
        # /* ===== 步骤3：声明长度超限；数据源：Content-Length=100MB+1 但正文很小；操作：1) 报长度上限 ===== */
        logger.info('开始声明长度超限用例')
        with tempfile.TemporaryDirectory() as folder:
            source = write_source(folder)
            opener = Opener(headers={'Content-Length': str(MAX_VIDEO_BYTES + 1)})
            report = download_videos(source, folder, opener=opener, delay=0)
            self.assertEqual(report['reason'], 'error')
            self.assertIn('视频响应长度无效或超过上限', report['error'])
            self.assertEqual(report['downloaded'], 0)
            self.assertEqual(list((Path(folder) / 'videos').glob('*.mp4')), [])
        logger.info('声明长度超限用例完成')

    def test_non_200_status_without_content_range_is_refused(self):
        # /* ===== 步骤4：状态码非 200；数据源：status=206 且无 Content-Range 头；操作：1) 报未返回完整响应 ===== */
        logger.info('开始状态码用例')
        with tempfile.TemporaryDirectory() as folder:
            source = write_source(folder)
            report = download_videos(source, folder, opener=Opener(status=206), delay=0)
            self.assertEqual(report['reason'], 'error')
            self.assertIn('视频接口未返回完整响应', report['error'])
            self.assertEqual(report['downloaded'], 0)
        logger.info('状态码用例完成')

    def test_symlinked_existing_file_is_not_reused(self):
        # /* ===== 步骤5：复用前查链接；数据源：已下载文件的 is_symlink 打桩为真；操作：1) 不当作可复用 2) 重新下载 ===== */
        logger.info('开始复用链接检查用例')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = write_source(root)
            first = download_videos(source, root, opener=Opener(), delay=0)
            self.assertEqual((first['downloaded'], first['reused']), (1, 0))
            saved = next((root / 'videos').glob('*.mp4'))
            real = Path.is_symlink

            def fake(path):
                return True if path.name == saved.name else real(path)

            with patch.object(Path, 'is_symlink', fake):
                second = download_videos(source, root, opener=Opener(), delay=0)
            self.assertEqual(second['reused'], 0)
            self.assertEqual(second['downloaded'], 1)
        logger.info('复用链接检查用例完成')


if __name__ == '__main__':
    unittest.main()