"""目录只给到区县时也要能和搜索结果对上，但不能认错区县。"""
import logging
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from sight_review_navigation import matching_sight_result

logger = logging.getLogger(__name__)
FIXTURE = Path(__file__).parent / 'fixtures' / 'sight-search-district-address.xml'
NAME = '松桦恋'


class DistrictAddressTests(unittest.TestCase):
    def setUp(self):
        self.root = ET.fromstring(FIXTURE.read_text('utf-8'))

    def test_district_address_matches(self):
        # /* ===== 步骤1：目录只给到区县；数据源：真机搜索页样本；操作：1) 能对上 ===== */
        logger.info('开始区县地址匹配测试')
        # 1.1 实测结果行写「吉林-抚松-长白山西坡…」，而目录地址只有「抚松」。
        self.assertIsNotNone(matching_sight_result(self.root, NAME, '抚松'))
        logger.info('区县地址匹配测试完成')

    def test_other_district_is_rejected(self):
        # /* ===== 步骤2：同名但别的区县；数据源：同一份样本；操作：1) 不认 ===== */
        logger.info('开始其他区县排除测试')
        self.assertIsNone(matching_sight_result(self.root, NAME, '安图'))
        logger.info('其他区县排除测试完成')

    def test_full_address_still_matches(self):
        # /* ===== 步骤3：完整地址；数据源：同一份样本；操作：1) 旧口径不受影响 ===== */
        logger.info('开始完整地址回归测试')
        self.assertIsNotNone(matching_sight_result(self.root, NAME, '长白山西坡北锦江谷地锦江大峡谷内'))
        logger.info('完整地址回归测试完成')


if __name__ == '__main__':
    unittest.main()