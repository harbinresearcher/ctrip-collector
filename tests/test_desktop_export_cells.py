"""桌面导出：列表/字典字段必须序列化成 JSON，不能落成空列。

变异测试发现：把 `desktop_export.cell` 里的 json.dumps 去掉，全量用例仍然全绿——
也就是说 9 个「导出 CSV」按钮的列表列被清空也没人发现。
"""
import csv
import io
import json
import logging
import tempfile
import unittest
from pathlib import Path

from desktop_export import cell, report_csv

logger = logging.getLogger(__name__)


def decode(payload):
    return list(csv.reader(io.StringIO(payload.decode('utf-8-sig'))))


class CellTests(unittest.TestCase):
    def test_list_and_dict_become_compact_json(self):
        # /* ===== 步骤1：列表/字典；数据源：构造值；操作：1) 紧凑 JSON 2) 不是空串 ===== */
        logger.info('开始列表序列化用例')
        self.assertEqual(cell(['免费取消', '含早餐']), '["免费取消","含早餐"]')
        self.assertEqual(cell({'k': 1, 'v': 'x'}), '{"k":1,"v":"x"}')
        logger.info('列表序列化用例完成')

    def test_scalars_and_none(self):
        # /* ===== 步骤2：普通值；数据源：数字/布尔/None；操作：1) 原样 2) None 空串 ===== */
        logger.info('开始标量用例')
        self.assertEqual(cell(4.7), '4.7')
        self.assertEqual(cell(3), '3')
        self.assertEqual(cell(True), 'True')
        self.assertEqual(cell(None), '')
        logger.info('标量用例完成')

    def test_formula_text_is_escaped(self):
        # /* ===== 步骤3：公式注入防护；数据源：以等号开头的文本；操作：1) 加前导单引号 ===== */
        logger.info('开始公式转义用例')
        self.assertTrue(cell('=1+1').startswith("'="))
        self.assertTrue(cell('+1').startswith("'+"))
        self.assertTrue(cell('@cmd').startswith("'@"))
        self.assertEqual(cell('普通文本'), '普通文本')
        # 3.1 列表/字典序列化后以 `[`/`{` 开头，JSON 数组本身不是公式，不需要也不应该加引号。
        self.assertEqual(cell(['=cmd']), '["=cmd"]')
        logger.info('公式转义用例完成')


class ReportCsvListColumnTests(unittest.TestCase):
    def test_list_field_survives_into_csv(self):
        # /* ===== 步骤4：整条导出；数据源：带列表字段的列表型报告；操作：1) 列在 2) 值不在 3) 内容为 JSON ===== */
        logger.info('开始列表列端到端用例')
        payload = {'source_method': 'android_restaurant_list_snapshot',
                   'report_file': 'restaurant-report.json',
                   'city': '抚松',
                   'restaurants': [{'name': '店A', 'tags': ['免费取消', '含早餐']},
                                   {'name': '店B', 'tags': []}]}
        with tempfile.TemporaryDirectory() as folder:
            data = report_csv(Path(folder), payload)
        rows = decode(data)
        self.assertEqual(rows[0], ['city', 'name', 'tags'])
        self.assertEqual(rows[1], ['抚松', '店A', '["免费取消","含早餐"]'])
        # 4.1 空列表仍然是 JSON，不是空白（旧实现这里会被清空）。
        self.assertEqual(rows[2], ['抚松', '店B', '[]'])
        logger.info('列表列端到端用例完成')


if __name__ == '__main__':
    unittest.main()