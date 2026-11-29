"""搜索结果标题后的「可订今日/可订明日」不能影响匹配。"""
import logging
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from sight_review_navigation import matching_sight_result

logger = logging.getLogger(__name__)
FIXTURE = Path(__file__).parent / 'fixtures' / 'sight-search-bookable-today.xml'
ADDRESS = '吉林省白山市抚松县西景区万达国际旅游度假区度假小镇I-163号'


class BookableMarkerTests(unittest.TestCase):
    def test_bookable_today_is_matched(self):
        # /* ===== 步骤1：真实搜索页（标题写「可订今日」）；数据源：真机样本；操作：1) 名称+地址匹配 ===== */
        logger.info('开始可订今日匹配测试')
        root = ET.fromstring(FIXTURE.read_text('utf-8'))
        # 1.1 之前只认「可订明日」，今天的结果因此永远搜不到。
        self.assertIsNotNone(matching_sight_result(root, '汉拿山温泉', ADDRESS))
        logger.info('可订今日匹配测试完成')

    def test_wrong_address_still_rejected(self):
        # /* ===== 步骤2：地址不符；数据源：同一份样本；操作：1) 不误认 ===== */
        logger.info('开始可订今日防误认测试')
        root = ET.fromstring(FIXTURE.read_text('utf-8'))
        self.assertIsNone(matching_sight_result(root, '汉拿山温泉', '某某路'))
        logger.info('可订今日防误认测试完成')


if __name__ == '__main__':
    unittest.main()