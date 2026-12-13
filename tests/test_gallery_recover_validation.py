"""中断图集恢复：参数校验必须先拦住不合规的编号，才轮到读盘。"""
import logging
import tempfile
import unittest
from pathlib import Path

from workbench_jobs import make_job

logger = logging.getLogger(__name__)


class GalleryRecoverValidationTests(unittest.TestCase):
    def test_rejects_missing_and_extra_parameters(self):
        # /* ===== 步骤1：缺参数/多参数；数据源：构造请求；操作：1) 抛 ValueError ===== */
        logger.info('开始图集恢复参数校验测试')
        with tempfile.TemporaryDirectory() as tmp:
            for request in ({'mode': 'sight_gallery_recover'},
                            {'mode': 'sight_gallery_recover', 'gallery_checkpoint_run': 'a' * 32, 'x': 1}):
                with self.subTest(request=request):
                    with self.assertRaises(ValueError) as caught:
                        make_job(request, Path(tmp))
                    self.assertIn('中断的景点图集', str(caught.exception))
        logger.info('图集恢复参数校验测试完成')

    def test_rejects_bad_run_id_shapes(self):
        # /* ===== 步骤2：编号不是 32 位小写十六进制；数据源：同构造；操作：1) 拒绝 ===== */
        logger.info('开始图集恢复编号校验测试')
        with tempfile.TemporaryDirectory() as tmp:
            for run_id in ('zzz', 'A' * 32, 'a' * 31, 'a' * 33, '../' + 'a' * 29, 123):
                with self.subTest(run_id=run_id):
                    with self.assertRaises(ValueError) as caught:
                        make_job({'mode': 'sight_gallery_recover', 'gallery_checkpoint_run': run_id}, Path(tmp))
                    # 2.1 编号会拼进文件名，校验不到位等于允许路径注入。
                    self.assertIn('任务编号无效', str(caught.exception))
        logger.info('图集恢复编号校验测试完成')


if __name__ == '__main__':
    unittest.main()