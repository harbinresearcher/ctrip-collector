"""对象快照可作身份旁证：单列一类，且不再进重扫队列。"""
import json
import logging
import tempfile
import unittest
from pathlib import Path

from coverage_audit import write_coverage_audit
from phone_queue import build_identity_queue

logger = logging.getLogger(__name__)


def sight_snapshot(folder, key, name, **extra):
    data = {'kind': 'sight', 'resource_id': key.split('-')[1], 'name': name, 'url': 'https://example.invalid/x'}
    data.update(extra)
    (folder / f'{key}-object.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


def phone_report(folder, key, name, reason='no_review_entry', verification=None):
    data = {'kind': 'sight', 'object_id': key.split('-')[1], 'place': name, 'reason': reason,
            'channel': 'android', 'target': None, 'count': 0}
    if verification:
        data['identity_verification'] = verification
    stamp = f'20261208T0000{abs(hash(key)) % 10000:04d}Z'
    (folder / f'report-{stamp}-{abs(hash(key)) % 0xffffff:06x}.json').write_text(
        json.dumps(data, ensure_ascii=False), encoding='utf-8')


class SnapshotIdentityTests(unittest.TestCase):
    def test_snapshot_splits_out_of_not_recorded(self):
        # /* ===== 步骤1：有快照 + 报告无身份字段；数据源：临时目录；操作：1) 单列 snapshot_title_only ===== */
        logger.info('开始快照旁证分类测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sight_snapshot(folder, 'sight-11', '有快照的景点')
            phone_report(folder, 'sight-11', '有快照的景点')
            sight_snapshot(folder, 'sight-22', '没快照的景点')  # 快照属于 22
            phone_report(folder, 'sight-33', '第三个景点')
            identity = write_coverage_audit(folder, persist=False)['summary']['coverage']['identity']
            # 1.1 sight-11 有快照 → 旁证类；sight-33 没有快照 → 仍是「没记录」。
            self.assertEqual(identity['identity_snapshot_title_only'], 1)
            self.assertEqual(identity['identity_not_recorded'], 1)
            self.assertEqual(identity['name_verified_only'], 0)
            self.assertEqual(identity['identity_unverified'], 0)
        logger.info('快照旁证分类测试完成')

    def test_queue_skips_snapshot_backed_objects(self):
        # /* ===== 步骤2：重扫队列；数据源：同上分类结果；操作：1) 只留真正缺证据的 ===== */
        logger.info('开始队列跳过快照对象测试')
        audit = {'objects': [
            {'object_key': 'sight-11', 'kind': 'sight', 'name': '有快照的景点', 'latest_phone_reason': 'no_review_entry',
             'phone_identity': {'snapshot_title_only': True}},
            {'object_key': 'sight-33', 'kind': 'sight', 'name': '第三个景点', 'latest_phone_reason': 'no_review_entry',
             'phone_identity': {'snapshot_title_only': False}},
        ]}
        report = build_identity_queue('.', audit)
        self.assertEqual([entry['object_key'] for entry in report['queue']], ['sight-33'])
        logger.info('队列跳过快照对象测试完成')


if __name__ == '__main__':
    unittest.main()