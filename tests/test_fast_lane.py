"""滑过已采旧数据时用大步长：续采才不至于每屏都白读。"""
import logging
import unittest

from runner import scroll_distance

logger = logging.getLogger(__name__)


class FastLaneTests(unittest.TestCase):
    def test_fast_lane_uses_big_step(self):
        # /* ===== 步骤1：正在滑过旧数据；数据源：fast=True；操作：1) 大步长 ===== */
        logger.info('开始快速通道测试')
        # 1.1 大步长固定 55%，不受停滞计数影响（这一段读到的一定是旧数据）。
        self.assertAlmostEqual(scroll_distance(0, fast=True), 0.55)
        self.assertAlmostEqual(scroll_distance(4, fast=True), 0.55)
        logger.info('快速通道测试完成')

    def test_normal_lane_unchanged(self):
        # /* ===== 步骤2：正常采集；数据源：fast=False；操作：1) 仍是递增小步长 ===== */
        logger.info('开始常规通道不变测试')
        self.assertAlmostEqual(scroll_distance(0), 0.20)
        self.assertAlmostEqual(scroll_distance(2), 0.50)
        self.assertAlmostEqual(scroll_distance(9), 0.65)
        logger.info('常规通道不变测试完成')


if __name__ == '__main__':
    unittest.main()