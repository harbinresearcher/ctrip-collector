"""搜索页丢了不能冒充「搜索里没有这个对象」。"""
import logging
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from sight_review_navigation import SearchLostError, search_result_or_lost

logger = logging.getLogger(__name__)
FIXTURES = Path(__file__).parent / 'fixtures'
SEARCH = ET.fromstring((FIXTURES / 'sight-search-bookable-today.xml').read_text('utf-8'))
DETAIL = ET.fromstring((FIXTURES / 'sight-detail-no-reviews.xml').read_text('utf-8'))
NAME = '汉拿山温泉'
ADDRESS = '吉林省白山市抚松县西景区万达国际旅游度假区度假小镇I-163号'


class SearchLostTests(unittest.TestCase):
    def test_match_is_returned(self):
        # /* ===== 步骤1：搜索结果里有匹配行；数据源：真机搜索页样本；操作：1) 返回该行 ===== */
        logger.info('开始命中返回测试')
        self.assertIsNotNone(search_result_or_lost(SEARCH, NAME, ADDRESS))
        logger.info('命中返回测试完成')

    def test_results_page_without_match_returns_none(self):
        # /* ===== 步骤2：停在搜索结果页但没匹配；数据源：同一份样本 + 别的地址；操作：1) 返回 None 继续等 ===== */
        logger.info('开始结果页无匹配测试')
        # 2.1 这时才是「搜索里可能没有这个对象」，由等待窗口决定是否记 search_not_found。
        self.assertIsNone(search_result_or_lost(SEARCH, NAME, '某某路'))
        logger.info('结果页无匹配测试完成')

    def test_lost_search_page_raises(self):
        # /* ===== 步骤3：不在搜索页；数据源：景点详情页样本；操作：1) 抛 SearchLostError ===== */
        logger.info('开始搜索页丢失测试')
        # 3.1 关键：不能当成 search_not_found——那会把设备/页面问题写成「对象不存在」。
        with self.assertRaises(SearchLostError):
            search_result_or_lost(DETAIL, NAME, ADDRESS)
        logger.info('搜索页丢失测试完成')


if __name__ == '__main__':
    unittest.main()