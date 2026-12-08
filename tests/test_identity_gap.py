"""缺身份但采到了数据，才是「数据可能记错归属」的风险面。"""
import logging
import unittest

from coverage_audit import identity_summary

logger = logging.getLogger(__name__)


def row(collected=0, verification=None, snapshot=False):
    identity = {'verification': verification} if verification is not None else {}
    if snapshot:
        identity['snapshot_title_only'] = True
    return {'latest_phone_reason': 'no_review_entry', 'phone_identity': identity,
            'phone_collected': collected, 'target': None, 'phone_target': None}


class IdentityGapTests(unittest.TestCase):
    def test_gap_without_data_is_not_risk(self):
        # /* ===== 步骤1：缺身份但没采到数据；数据源：构造行；操作：1) 不计入风险面 ===== */
        logger.info('开始无数据缺口测试')
        result = identity_summary([row(collected=0), row(collected=0, snapshot=True)])
        self.assertEqual(result['identity_not_recorded'], 1)
        self.assertEqual(result['identity_snapshot_title_only'], 1)
        # 1.1 采到 0 条的对象缺身份，不会让任何已采数据记错对象。
        self.assertEqual(result['identity_gap_with_data'], 0)
        logger.info('无数据缺口测试完成')

    def test_gap_with_data_is_counted(self):
        # /* ===== 步骤2：缺身份且采到了数据；数据源：同构造；操作：1) 计入风险面 ===== */
        logger.info('开始有数据缺口测试')
        result = identity_summary([row(collected=7), row(collected=3, snapshot=True)])
        self.assertEqual(result['identity_gap_with_data'], 1)
        logger.info('有数据缺口测试完成')

    def test_verified_objects_never_counted(self):
        # /* ===== 步骤3：已核验对象；数据源：同构造；操作：1) 不进风险面 ===== */
        logger.info('开始已核验不计入测试')
        result = identity_summary([row(collected=9, verification='screen_title_name_only')])
        self.assertEqual(result['identity_gap_with_data'], 0)
        self.assertEqual(result['name_verified_only'], 1)
        logger.info('已核验不计入测试完成')


if __name__ == '__main__':
    unittest.main()