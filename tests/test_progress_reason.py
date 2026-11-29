"""「跑不动」要分成两种：卡住 vs 这一侧列表到底。"""
import logging
import unittest

from runner import progress_reason

logger = logging.getLogger(__name__)


class ProgressReasonTests(unittest.TestCase):
    def test_screen_not_moving_is_stalled(self):
        # /* ===== 步骤1：屏幕连续不变；数据源：计数；操作：1) 判 stalled_unverified ===== */
        logger.info('开始卡住判定测试')
        # 1.1 滑不动是「我们卡住了」，不是平台到顶。
        self.assertEqual(progress_reason(5, 0, 0), 'stalled_unverified')
        self.assertEqual(progress_reason(6, 0, 9), 'stalled_unverified')
        logger.info('卡住判定测试完成')

    def test_no_cards_is_stalled(self):
        # /* ===== 步骤2：一直解析不出卡片；数据源：空屏计数；操作：1) 判 stalled_unverified ===== */
        logger.info('开始空白屏判定测试')
        self.assertEqual(progress_reason(0, 15, 0), 'stalled_unverified')
        logger.info('空白屏判定测试完成')

    def test_moving_but_no_new_reviews_is_capped(self):
        # /* ===== 步骤3：能滑但没新点评；数据源：汉拿山温泉实测；操作：1) 判 source_capped ===== */
        logger.info('开始到顶判定测试')
        # 3.1 列表还在动、内容都是见过的：这是通道到顶（55 个作者 vs 全部 520）。
        self.assertEqual(progress_reason(0, 0, 6), 'source_capped')
        self.assertEqual(progress_reason(2, 0, 7), 'source_capped')
        logger.info('到顶判定测试完成')

    def test_healthy_progress_returns_none(self):
        # /* ===== 步骤4：正常推进；数据源：计数很小；操作：1) 不停 ===== */
        logger.info('开始正常推进测试')
        self.assertIsNone(progress_reason(0, 0, 0))
        self.assertIsNone(progress_reason(1, 0, 3))
        logger.info('正常推进测试完成')


if __name__ == '__main__':
    unittest.main()