"""csV 单元格：列表/字典/浮点不能被静默丢成空列（酒店列表的筛选条件就是列表）。"""
import logging
import unittest

from hotel_list_export import hotel_list_rows
from hotel_quote_export import csv_cell

logger = logging.getLogger(__name__)


class CsvCellTests(unittest.TestCase):
    def test_list_and_dict_are_serialized(self):
        # /* ===== 步骤1：列表/字典；数据源：直接调用；操作：1) 输出 JSON 文本 2) 不落空 ===== */
        logger.info('开始列表单元格用例')
        # 1.1 酒店列表的 visible_filters 是列表，旧实现返回空字符串，整列在导出里消失。
        self.assertEqual(csv_cell(['免费取消', '含早餐']), '["免费取消","含早餐"]')
        self.assertEqual(csv_cell({'a': 1}), '{"a":1}')
        logger.info('列表单元格用例完成')

    def test_numbers_and_none(self):
        # /* ===== 步骤2：数字保留原值，None 写空 ===== */
        logger.info('开始数字单元格用例')
        self.assertEqual(csv_cell(123), 123)
        self.assertEqual(csv_cell(4.7), 4.7)
        self.assertEqual(csv_cell(None), '')
        logger.info('数字单元格用例完成')

    def test_formula_guard_still_applies(self):
        # /* ===== 步骤3：公式转义不能被这次改动带坏 ===== */
        logger.info('开始公式转义用例')
        for value in ('=1+1', '+1', '-1', '@x'):
            with self.subTest(value=value):
                self.assertTrue(str(csv_cell(value)).startswith("'"))
        logger.info('公式转义用例完成')

    def test_hotel_list_filters_survive(self):
        # /* ===== 步骤4：真实行构造；操作：筛选条件列不再为空 ===== */
        logger.info('开始酒店列表筛选用例')
        report = {'query': {'location': '哈尔滨', 'visible_filters': ['免费取消'],
                            'confirmed_quick_filters': ['4.5分以上'],
                            'stay_dates': ['2026-12-20', '2026-12-21']},
                  'hotels': [{'name': '某酒店'}], 'screens': [], 'captured_at': '2026-12-01T00:00:00Z'}
        row = list(hotel_list_rows(report, 'r.json'))[0]
        self.assertEqual(csv_cell(row.get('visible_filters')), '["免费取消"]')
        logger.info('酒店列表筛选用例完成')


if __name__ == '__main__':
    unittest.main()