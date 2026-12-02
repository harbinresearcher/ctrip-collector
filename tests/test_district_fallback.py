"""目录地址是片区名时，用区县兜底匹配（名称仍须唯一）。"""
import logging
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from sight_review_navigation import matching_sight_result

logger = logging.getLogger(__name__)
FIXTURE = Path(__file__).parent / 'fixtures' / 'sight-search-district-address.xml'
NAME = '松桦恋'


class DistrictFallbackTests(unittest.TestCase):
    def setUp(self):
        self.root = ET.fromstring(FIXTURE.read_text('utf-8'))

    def test_district_is_used_when_address_missing(self):
        # /* ===== 步骤1：地址对不上但区县能对上；数据源：真机搜索页样本；操作：1) 命中 ===== */
        logger.info('开始区县兜底测试')
        # 1.1 实测「骑行公园」这类对象：目录地址是片区名，结果显示街道，只能靠区县「抚松」兜底。
        self.assertIsNotNone(matching_sight_result(self.root, NAME, '长白山国际度假区', district='抚松'))
        logger.info('区县兜底测试完成')

    def test_wrong_district_is_rejected(self):
        # /* ===== 步骤2：区县不符；数据源：同一份样本；操作：1) 不认 ===== */
        logger.info('开始错误区县测试')
        self.assertIsNone(matching_sight_result(self.root, NAME, '长白山国际度假区', district='安图'))
        logger.info('错误区县测试完成')

    def test_district_does_not_overwrite_full_address_rule(self):
        # /* ===== 步骤3：绑定对象编号的证据要求完整地址；数据源：同一份样本；操作：1) 区县不能放行 ===== */
        logger.info('开始完整地址优先测试')
        # 3.1 require_full_search_address 是给「按对象 ID 落的产物」用的，不能被区县兜底绕过。
        self.assertIsNone(matching_sight_result(self.root, NAME, '长白山国际度假区',
                                                require_full_search_address=True, district='抚松'))
        logger.info('完整地址优先测试完成')


if __name__ == '__main__':
    unittest.main()