"""手机侧对象身份核验要能分三类计数：ID 核过 / 只核名称 / 操作者声明。"""
import logging
import unittest

from coverage_audit import identity_summary

logger = logging.getLogger(__name__)


def obj(verified=False, source='evidence_manifest', reason='target_scanned', target=0, phone_target=0):
    return {'latest_phone_reason': reason,
            'target': target, 'phone_target': phone_target,
            'phone_identity': {'source': source, 'id_verified': verified,
                               'verification': 'screen_title_name_only'}}


class IdentitySummaryTests(unittest.TestCase):
    def test_three_classes_are_counted(self):
        # /* ===== 步骤1：三种身份来源；数据源：对象行；操作：1) 分类计数 ===== */
        logger.info('开始身份分类计数测试')
        result = identity_summary([
            obj(verified=True),
            obj(),
            obj(source='operator_declared'),
        ])
        # 1.1 ID 回读、只核名称、操作者声明必须分开，不能都算「已验证」。
        self.assertEqual(result['objects_with_phone_report'], 3)
        self.assertEqual(result['id_verified'], 1)
        self.assertEqual(result['name_verified_only'], 1)
        self.assertEqual(result['operator_declared'], 1)
        logger.info('身份分类计数测试完成')

    def test_objects_without_phone_report_are_excluded(self):
        # /* ===== 步骤2：没有手机报告的对象；数据源：只有网页目标；操作：1) 不计入 ===== */
        logger.info('开始无手机报告排除测试')
        result = identity_summary([{'phone_target': 10}, obj()])
        self.assertEqual(result['objects_with_phone_report'], 1)
        logger.info('无手机报告排除测试完成')

    def test_current_project_state_is_honest(self):
        # /* ===== 步骤3：本项目现状；数据源：真实报告（identity_id_verified 恒 false）；操作：1) 如实统计 ===== */
        logger.info('开始现状诚实性测试')
        result = identity_summary([obj() for _ in range(5)])
        # 3.1 只核名称时 id_verified 必须是 0，不能因为「来源是证据文件」就记成已验证。
        self.assertEqual(result['id_verified'], 0)
        self.assertEqual(result['name_verified_only'], 5)
        logger.info('现状诚实性测试完成')

    def test_count_corroborated_needs_both_counts(self):
        # /* ===== 步骤4：点评总数也能对上；数据源：两条通道目标一致；操作：1) 记印证过 ===== */
        logger.info('开始总数印证测试')
        result = identity_summary([
            obj(target=1099, phone_target=1099),
            obj(target=520, phone_target=455),
            obj(target=0, phone_target=0),
        ])
        # 4.1 只有两侧目标都已知且完全相同才算印证；缺一边或不等都不算。
        self.assertEqual(result['count_corroborated'], 1)
        logger.info('总数印证测试完成')


if __name__ == '__main__':
    unittest.main()