"""两条通道在同一对象上的采到量是否一致：用来佐证平台侧发放上限。"""
import logging
import unittest

from coverage_audit import coverage_summary, cross_channel_agreement

logger = logging.getLogger(__name__)


def row(**changes):
    base = {'target': 1099, 'collected': 577, 'missing': 522,
            'phone_target': 1099, 'phone_collected': 577, 'phone_missing': 522,
            'gap_reason': 'channel_capped', 'latest_phone_reason': 'stalled_unverified'}
    base.update(changes)
    return base


class CrossChannelTests(unittest.TestCase):
    def test_exact_agreement_is_counted(self):
        # /* ===== 步骤1：两通道采到同一数；数据源：长白山西景区实测；操作：1) 计入完全一致 ===== */
        logger.info('开始完全一致测试')
        result = cross_channel_agreement([row()])
        # 1.1 577 / 577 是实测数据：两个通道独立采集停在同一数。
        self.assertEqual(result['objects_both_channels'], 1)
        self.assertEqual(result['objects_exact'], 1)
        self.assertEqual(result['objects_within_tolerance'], 1)
        logger.info('完全一致测试完成')

    def test_small_difference_is_within_tolerance(self):
        # /* ===== 步骤2：差 3 条；数据源：讷殷古城实测（217 / 214）；操作：1) 计入容差内 ===== */
        logger.info('开始容差测试')
        result = cross_channel_agreement([row(collected=217, phone_collected=214)])
        self.assertEqual(result['objects_exact'], 0)
        self.assertEqual(result['objects_within_tolerance'], 1)
        logger.info('容差测试完成')

    def test_one_channel_missing_is_excluded(self):
        # /* ===== 步骤3：只有一条通道采过；数据源：单通道对象；操作：1) 不算一致 ===== */
        logger.info('开始单通道排除测试')
        result = cross_channel_agreement([row(phone_collected=0, phone_missing=1099)])
        self.assertEqual(result['objects_both_channels'], 0)
        self.assertEqual(result['objects_exact'], 0)
        logger.info('单通道排除测试完成')

    def test_summary_exposes_metric(self):
        # /* ===== 步骤4：对账输出里能看到这个指标；数据源：coverage_summary；操作：1) 字段存在 ===== */
        logger.info('开始对账字段测试')
        coverage = coverage_summary([row()])
        self.assertEqual(coverage['cross_channel']['objects_exact'], 1)
        logger.info('对账字段测试完成')

    def test_phone_room_lists_objects_worth_more_collection(self):
        # /* ===== 步骤5：网页比手机多很多；数据源：雾凇漂流实测 96 / 60；操作：1) 计入补采名单 ===== */
        logger.info('开始补采名单测试')
        result = cross_channel_agreement([row(collected=96, phone_collected=60)])
        # 5.1 网页已经采到 96、手机只有 60：手机侧还有 36 条空间，值得补采。
        self.assertEqual(result['phone_room_objects'], 1)
        self.assertEqual(result['phone_room_reviews'], 36)
        logger.info('补采名单测试完成')

    def test_small_gap_is_not_actionable_room(self):
        # /* ===== 步骤5.5：差 3 条；数据源：讷殷古城实测 217 / 214；操作：1) 不进补采名单 ===== */
        logger.info('开始小差量不计入测试')
        result = cross_channel_agreement([row(collected=217, phone_collected=214)])
        # 5.5.1 差 1~3 条是两条通道的边界抖动，反复补也补不平。
        self.assertEqual(result['phone_room_objects'], 0)
        self.assertEqual(result['phone_room_reviews'], 0)
        self.assertEqual(result['phone_gap_within_tolerance_objects'], 1)
        logger.info('小差量不计入测试完成')

    def test_phone_ahead_is_not_room(self):
        # /* ===== 步骤6：手机反而更多；数据源：手机优先对象；操作：1) 不算网页有空间 ===== */
        logger.info('开始手机领先测试')
        result = cross_channel_agreement([row(collected=50, phone_collected=577)])
        self.assertEqual(result['phone_room_objects'], 0)
        self.assertEqual(result['phone_room_reviews'], 0)
        logger.info('手机领先测试完成')


if __name__ == '__main__':
    unittest.main()