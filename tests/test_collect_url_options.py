"""命令行采集入口的函数签名：每日额度上限必须一路传到入库边界。

`--drive --daily-quota` 依赖 collect_url 转发 max_new；这份守卫防止它被中间层吞掉
（吞掉的后果是每个对象都 TypeError，整轮全失败）。
"""
import logging
import unittest
from unittest.mock import patch

import app

logger = logging.getLogger(__name__)


class CollectUrlOptionsTests(unittest.TestCase):
    def test_max_new_reaches_network_collector(self):
        # /* ===== 步骤1：网页对象；数据源：景点详情链接；操作：1) 看 collect_network 收到什么 ===== */
        logger.info('开始额度上限转发用例')
        captured = {}

        def fake_collect_network(target, output, limit, stop, emit, *, max_new=None):
            captured.update(target=target, limit=limit, max_new=max_new)
            return {'reason': 'target_reached', 'new_count': 2}

        with patch.object(app, 'collect_network', fake_collect_network), \
                patch.object(app, 'load_target', lambda url: {'kind': 'sight', 'url': url}):
            result = app.collect_url('https://you.ctrip.com/sight/city1/136039.html',
                                     'out', 5, None, None, max_new=2)
        self.assertEqual(result['new_count'], 2)
        self.assertEqual(captured['max_new'], 2)
        self.assertEqual(captured['limit'], 5)
        logger.info('额度上限转发用例完成')

    def test_max_new_defaults_to_none(self):
        # /* ===== 步骤2：不传额度时保持原行为（不限新增）===== */
        logger.info('开始默认额度用例')
        captured = {}

        def fake_collect_network(target, output, limit, stop, emit, *, max_new=None):
            captured['max_new'] = max_new
            return {'reason': 'target_reached'}

        with patch.object(app, 'collect_network', fake_collect_network), \
                patch.object(app, 'load_target', lambda url: {'kind': 'sight', 'url': url}):
            app.collect_url('https://you.ctrip.com/sight/city1/136039.html', 'out', 5)
        self.assertIsNone(captured['max_new'])
        logger.info('默认额度用例完成')

    def test_hotel_branch_does_not_forward_max_new(self):
        # /* ===== 步骤3：酒店走浏览器通道；数据源：酒店详情链接；操作：1) 不传入库上限，也不报错 ===== */
        logger.info('开始酒店通道用例')
        captured = {}

        def fake_collect_hotel(url, output, limit, stop, emit):
            captured.update(url=url, limit=limit)
            return {'reason': 'public_snapshot_only'}

        with patch.object(app, 'collect_hotel', fake_collect_hotel):
            result = app.collect_url('https://hotels.ctrip.com/hotels/123456.html',
                                     'out', 5, None, None, max_new=2)
        self.assertEqual(result['reason'], 'public_snapshot_only')
        self.assertEqual(captured['limit'], 5)
        logger.info('酒店通道用例完成')


if __name__ == '__main__':
    unittest.main()