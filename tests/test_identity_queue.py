"""身份补核验队列：只列最近报告没有身份证据的对象。"""
import logging
import unittest

from phone_queue import build_identity_queue

logger = logging.getLogger(__name__)


def row(key, reason='no_review_entry', verification=None, collected=0, target=None):
    identity = {} if verification is None else {'verification': verification,
                                                'source': 'screen_title', 'id_verified': False}
    return {'object_key': key, 'name': f'对象{key}', 'kind': 'sight', 'latest_phone_reason': reason,
            'phone_identity': identity, 'phone_collected': collected, 'target': target}


class IdentityQueueTests(unittest.TestCase):
    def test_lists_only_missing_identity(self):
        # /* ===== 步骤1：混合队列；数据源：构造的对账行；操作：1) 只留没有身份字段的 ===== */
        logger.info('开始身份补核验队列测试')
        audit = {'objects': [row('sight-1'), row('sight-2', verification='screen_title_name_only'),
                             row('sight-3', reason=None)]}
        report = build_identity_queue('.', audit)
        # 1.1 sight-2 已有身份证据、sight-3 没有手机报告，都不进队列。
        self.assertEqual([entry['object_key'] for entry in report['queue']], ['sight-1'])
        self.assertEqual(report['summary']['needs_reverify'], 1)
        self.assertIn('--phone-target', report['queue'][0]['command'])
        logger.info('身份补核验队列测试完成')

    def test_includes_objects_with_no_gap(self):
        # /* ===== 步骤2：采数已到位但缺身份；数据源：同构造；操作：1) 仍然列出 ===== */
        logger.info('开始无缺口仍入队测试')
        audit = {'objects': [row('sight-9', reason='target_reached', collected=10, target=10)]}
        report = build_identity_queue('.', audit)
        self.assertEqual([entry['object_key'] for entry in report['queue']], ['sight-9'])
        logger.info('无缺口仍入队测试完成')

    def test_rejects_bad_keys_and_limits(self):
        # /* ===== 步骤3：旧表键与上限；数据源：同构造；操作：1) 跳过非对象键 2) 上限生效 ===== */
        logger.info('开始队列过滤与上限测试')
        audit = {'objects': [row('mobile:123'), row('sight-1'), row('sight-2')]}
        report = build_identity_queue('.', audit, max_objects=1)
        self.assertEqual(len(report['queue']), 1)
        self.assertEqual(report['max_objects'], 1)
        # 3.1 上限只截队列，不能把「一共要重扫几个」也截小：
        #     sight-1 与 sight-2 都需要重扫，返回 1 条但总数必须是 2。
        self.assertEqual(report['summary']['needs_reverify'], 2)
        self.assertEqual(report['summary']['returned'], 1)
        logger.info('队列过滤与上限测试完成')


if __name__ == '__main__':
    unittest.main()