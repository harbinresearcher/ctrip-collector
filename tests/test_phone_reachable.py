"""手机侧也要有「可得量」口径：只有写明列表到底的对象才算到顶。"""
import logging
import unittest

from coverage_audit import coverage_summary

logger = logging.getLogger(__name__)


def row(**changes):
    base = {'target': 100, 'collected': 100, 'missing': 0,
            'phone_target': 520, 'phone_collected': 60, 'phone_missing': 460,
            'gap_reason': 'complete', 'latest_phone_reason': 'source_capped'}
    base.update(changes)
    return base


class PhoneReachableTests(unittest.TestCase):
    def test_capped_object_counts_collected_as_reachable(self):
        # /* ===== 步骤1：对象写明列表到底；数据源：对象行；操作：1) 可得量=已采 ===== */
        logger.info('开始手机可得量测试')
        phone = coverage_summary([row()])['phone']
        # 1.1 平台写 520、通道只给 60：可得量就是 60，比率 1.0。
        self.assertEqual(phone['target'], 520)
        self.assertEqual(phone['collected'], 60)
        self.assertEqual(phone['reachable']['target'], 60)
        self.assertEqual(phone['reachable']['ratio'], 1.0)
        self.assertEqual(phone['reachable']['capped_objects'], 1)
        logger.info('手机可得量测试完成')

    def test_stalled_object_is_not_treated_as_capped(self):
        # /* ===== 步骤2：只是滑不动；数据源：对象行；操作：1) 仍按平台目标计 ===== */
        logger.info('开始停滞不折算测试')
        phone = coverage_summary([row(phone_target=1099, phone_collected=119, phone_missing=980,
                                      latest_phone_reason='stalled_unverified')])['phone']
        # 2.1 滑不动可能还有内容，不能折成「已到顶」。
        self.assertEqual(phone['reachable']['target'], 1099)
        self.assertEqual(phone['reachable']['stalled_objects'], 1)
        self.assertEqual(phone['reachable']['capped_objects'], 0)
        self.assertAlmostEqual(phone['reachable']['ratio'], round(119 / 1099, 4))
        logger.info('停滞不折算测试完成')

    def test_mixed_objects_sum_correctly(self):
        # /* ===== 步骤3：一个到顶 + 一个未到顶；数据源：两行；操作：1) 分母正确 ===== */
        logger.info('开始混合口径测试')
        phone = coverage_summary([
            row(),
            row(phone_target=200, phone_collected=50, phone_missing=150,
                latest_phone_reason='target_scanned'),
        ])['phone']
        # 3.1 分母 = 到顶对象的已采 60 + 未到顶对象的目标 200。
        self.assertEqual(phone['reachable']['target'], 260)
        self.assertEqual(phone['collected'], 110)
        self.assertAlmostEqual(phone['reachable']['ratio'], round(110 / 260, 4))
        logger.info('混合口径测试完成')

    def test_unknown_target_counts_only_toward_total_collected(self):
        phone = coverage_summary([
            row(),
            row(phone_target=100, phone_collected=20, phone_missing=80,
                latest_phone_reason='target_scanned'),
            row(phone_target=None, phone_collected=100, phone_missing=None,
                latest_phone_reason='stalled_unverified'),
        ])['phone']
        self.assertEqual(phone['collected'], 180)
        self.assertEqual(phone['reachable']['target'], 160)
        self.assertEqual(phone['reachable']['collected'], 80)
        self.assertEqual(phone['reachable']['ratio'], 0.5)


if __name__ == '__main__':
    unittest.main()
