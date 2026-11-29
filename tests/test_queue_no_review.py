"""平台没有点评入口的对象不该进手机待办。"""
import json
import logging
import tempfile
import unittest
from pathlib import Path

from phone_queue import write_phone_queue

logger = logging.getLogger(__name__)


def snapshot(folder, identity, name='景点'):
    (Path(folder) / f'sight-{identity}-object.json').write_text(json.dumps(
        {'kind': 'sight', 'resource_id': identity, 'name': name, 'display_total': 10,
         'url': f'https://you.ctrip.com/sight/a1/{identity}.html'}, ensure_ascii=False), encoding='utf-8')


def phone_report(folder, identity, reason, extra=None):
    data = {'kind': 'sight', 'object_id': str(identity), 'place': '景点', 'reason': reason, 'count': 0}
    if extra:
        data.update(extra)
    (Path(folder) / f'report-20261129T1000{identity:02d}-abcde1.json').write_text(
        json.dumps(data, ensure_ascii=False), encoding='utf-8')


class NoReviewQueueTests(unittest.TestCase):
    def test_no_review_entry_is_skipped_with_reason(self):
        # /* ===== 步骤1：手机详情页没有点评入口；数据源：真实报告；操作：1) 不进待办 2) 说明原因 ===== */
        logger.info('开始没有点评入口队列测试')
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            root = Path(folder)
            snapshot(root, 11)
            phone_report(root, 11, 'no_review_entry', {'review_entry_missing': True, 'detail_seen': True})
            result = write_phone_queue(root)
            # 1.1 不该再排进待办：重复导航只会白跑。
            self.assertEqual(result['queue'], [])
            self.assertEqual(result['skipped'][0]['reason'], 'no_review_entry')
            self.assertIn('没有可采点评', result['skipped'][0]['detail'])
        logger.info('没有点评入口队列测试完成')

    def test_never_collected_still_queued(self):
        # /* ===== 步骤2：从未采过的对象；数据源：只有网页证据；操作：1) 仍在待办 ===== */
        logger.info('开始从未采过仍在队列测试')
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            root = Path(folder)
            snapshot(root, 12)
            result = write_phone_queue(root)
            self.assertEqual(len(result['queue']), 1)
            self.assertEqual(result['queue'][0]['reason'], 'never_collected')
        logger.info('从未采过仍在队列测试完成')


if __name__ == '__main__':
    unittest.main()