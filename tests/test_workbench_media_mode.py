"""图片/视频任务的模式校验：只接受 media 与 video_media。

变异测试发现：把 `mode not in {'media', 'video_media'}` 这一条件去掉，全量用例仍然全绿——
带别的工作台模式（例如 sight_detail）的请求会被当成图片任务执行。
"""
import logging
import tempfile
import unittest
from pathlib import Path

from workbench_media_jobs import prepare_media_job

logger = logging.getLogger(__name__)


def request(**overrides):
    base = {'mode': 'media', 'source_file': 'hotel-123.jsonl', 'media_limit': 20}
    base.update(overrides)
    return base


class ModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        (self.folder / 'hotel-123.jsonl').write_text('{}\n', encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def test_media_mode_is_accepted(self):
        # /* ===== 步骤1：图片模式；数据源：media；操作：1) 返回可执行 job ===== */
        logger.info('开始图片模式用例')
        self.assertTrue(callable(prepare_media_job(request(), self.folder)))
        logger.info('图片模式用例完成')

    def test_video_media_mode_is_accepted(self):
        # /* ===== 步骤2：视频模式；数据源：video_media；操作：1) 同样返回 job ===== */
        logger.info('开始视频模式用例')
        self.assertTrue(callable(prepare_media_job(request(mode='video_media'), self.folder)))
        logger.info('视频模式用例完成')

    def test_other_modes_are_refused(self):
        # /* ===== 步骤3：别的模式；数据源：sight_detail / 缺失 / None；操作：1) 一律拒绝 ===== */
        logger.info('开始别的模式用例')
        for bad in ('sight_detail', '', None, 'MEDIA'):
            with self.subTest(mode=bad):
                with self.assertRaisesRegex(ValueError, '请选择输出目录中有效的对象评论文件'):
                    prepare_media_job(request(mode=bad), self.folder)
        logger.info('别的模式用例完成')

    def test_limit_bounds_are_checked(self):
        # /* ===== 步骤4：预算边界；数据源：0/100001/字符串；操作：1) 拒绝 ===== */
        logger.info('开始预算边界用例')
        for bad in (0, 100001, '20', True):
            with self.subTest(limit=bad):
                with self.assertRaisesRegex(ValueError, '图片数量上限'):
                    prepare_media_job(request(media_limit=bad), self.folder)
        logger.info('预算边界用例完成')


if __name__ == '__main__':
    unittest.main()