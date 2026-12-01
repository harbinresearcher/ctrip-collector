"""搜索定位不到对象要和「页面认不出」分开计数。"""
import logging
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from runner import Adb, scan_phone_target
from sight_review_navigation import SearchMissError, wait_for

logger = logging.getLogger(__name__)

BLANK = ('<hierarchy><node package="ctrip.android.view" bounds="[0,0][1080,2400]">'
         '<node text="携程" bounds="[0,0][400,80]"/></node></hierarchy>')


class SearchMissTests(unittest.TestCase):
    def test_search_miss_is_its_own_exception(self):
        # /* ===== 步骤1：搜索等不到匹配行；数据源：假设备一直返回无关页面；操作：1) 抛 SearchMissError ===== */
        logger.info('开始搜索未命中异常测试')
        stop = threading.Event()
        device = Adb('adb', 'test')
        with patch('sight_review_navigation.read_screen', return_value=None):
            with self.assertRaises(SearchMissError):
                wait_for(device, stop, lambda root: None, '搜索没匹配', reads=3, error=SearchMissError)
        logger.info('搜索未命中异常测试完成')

    def test_scan_records_search_not_found(self):
        # /* ===== 步骤2：定位不到对象；数据源：空白页；操作：1) 报告原因写 search_not_found ===== */
        logger.info('开始 search_not_found 记录测试')
        adb = Adb('adb', 'test')
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(adb, 'ensure_foreground'), \
                patch.object(adb, 'snapshot', return_value=BLANK), \
                patch('time.sleep'):
            result = scan_phone_target(adb, 'sight', '某景点', Path(folder), object_id='9',
                                       identity_source='evidence_manifest',
                                       unreached_reason='search_not_found')
        # 2.1 与 arrival_failed 分开：调用方明确说「搜索里没有这个对象」时才这么记。
        self.assertEqual(result['reason'], 'search_not_found')
        self.assertIn('定位', result['error'])
        logger.info('search_not_found 记录测试完成')


if __name__ == '__main__':
    unittest.main()