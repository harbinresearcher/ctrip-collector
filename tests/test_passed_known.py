"""续采要先滑过已采区域，才能判「这一侧到底」。"""
import logging
import unittest

from runner import progress_reason

logger = logging.getLogger(__name__)


class PassedKnownTests(unittest.TestCase):
    def test_no_new_before_known_region_is_not_capped(self):
        # /* ===== 步骤1：还没滑过旧点评；数据源：续采从顶部开始；操作：1) 不判到顶 ===== */
        logger.info('开始已知区未通过测试')
        # 1.1 已采 119 条时，前几屏全是旧数据，不能因为 6 屏没新增就说到底了。
        self.assertIsNone(progress_reason(0, 0, 6, passed_known=False))
        self.assertIsNone(progress_reason(0, 0, 20, passed_known=False))
        logger.info('已知区未通过测试完成')

    def test_no_new_after_known_region_is_capped(self):
        # /* ===== 步骤2：已滑过旧点评；数据源：本次读数达到已采数；操作：1) 判到顶 ===== */
        logger.info('开始已知区通过测试')
        self.assertEqual(progress_reason(0, 0, 6, passed_known=True), 'source_capped')
        logger.info('已知区通过测试完成')

    def test_stall_is_reported_regardless(self):
        # /* ===== 步骤3：屏幕不动；数据源：计数；操作：1) 一直是卡住 ===== */
        logger.info('开始卡住不受影响测试')
        # 3.1 滑不动与是否滑过旧数据无关，照样算卡住。
        self.assertEqual(progress_reason(5, 0, 0, passed_known=False), 'stalled_unverified')
        self.assertEqual(progress_reason(0, 15, 0, passed_known=True), 'stalled_unverified')
        logger.info('卡住不受影响测试完成')


if __name__ == '__main__':
    unittest.main()