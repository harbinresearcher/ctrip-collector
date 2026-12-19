"""酒店列表 CSV 的容量边界（issue #62）：恰好等于上限成功、少一字节报体积错误、失败后原报告不变。

用小型合成报告 + 真实 open_hotel_list_csv；上限通过临时调低 hotel_list_export.MAX_CSV_BYTES 触发。
"""
import csv
import io
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hotel_list_export
from hotel_list_export import open_hotel_list_csv

logger = logging.getLogger(__name__)
NAME = 'app-hotel-list-' + 'e' * 32 + '.json'
DIGEST = 'f' * 64
CAPTURED = '2026-12-17T00:00:00Z'
HOTEL = '长白山万达锦华度假酒店, "含引号"\n第二行'


def report(*, hotels=True):
    rows = [{'name': HOTEL, 'amenity_labels': ['会员早餐', '亲子酒店'], 'starting_price_display': '¥489起',
             'screens_seen': [1]},
            {'name': '长白山鲁能胜地瑞士酒店', 'starting_price_display': '¥592起', 'screens_seen': [1]}] if hotels else []
    return {
        'source_method': 'android_hotel_list_snapshot',
        'captured_at': CAPTURED,
        'query': {'location': '抚松(白山)', 'stay_dates': ['10-18', '10-19'], 'room_guest_label': '1间1人',
                  'visible_filters': ['欢迎度排序', '免费取消,含早"餐"'],
                  'confirmed_quick_filters': []},
        'hotels': rows,
        'screens': [{'index': 1, 'hotel_cards': len(rows), 'hotel_rows': list(range(len(rows))),
                     'raw_hash': DIGEST, 'captured_at': CAPTURED}],
    }


def write(folder, payload):
    path = Path(folder) / NAME
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    return path


def read_all(folder, limit=None):
    if limit is None:
        stream = open_hotel_list_csv(folder, NAME)
    else:
        with patch.object(hotel_list_export, 'MAX_CSV_BYTES', limit):
            stream = open_hotel_list_csv(folder, NAME)
    try:
        return stream.read()
    finally:
        stream.close()


class HotelListSizeLimitTests(unittest.TestCase):
    def test_exact_limit_succeeds_with_hotels(self):
        # /* ===== 步骤1：有酒店的报告；数据源：实测字节长度；操作：1) 上限取该长度必须成功 ===== */
        logger.info('开始有酒店恰好上限用例')
        with tempfile.TemporaryDirectory() as folder:
            write(folder, report())
            data = read_all(folder)
            self.assertTrue(data.startswith(b'\xef\xbb\xbf'))
            self.assertIn('长白山万达锦华度假酒店'.encode('utf-8'), data)
            self.assertEqual(read_all(folder, limit=len(data)), data)
        logger.info('有酒店恰好上限用例完成')

    def test_one_byte_short_refuses_and_keeps_report_intact(self):
        # /* ===== 步骤2：少一字节；数据源：len-1；操作：1) 报体积错误 2) 原报告不变 3) 之后仍能导出 ===== */
        logger.info('开始少一字节用例')
        with tempfile.TemporaryDirectory() as folder:
            path = write(folder, report())
            data = read_all(folder)
            original = path.read_bytes()
            with patch.object(hotel_list_export, 'MAX_CSV_BYTES', len(data) - 1):
                with self.assertRaisesRegex(ValueError, '酒店搜索结果 CSV 超过可导出的体积'):
                    open_hotel_list_csv(folder, NAME)
            self.assertEqual(path.read_bytes(), original)
            # 3.1 失败之后同一目录仍能正常导出。
            self.assertEqual(read_all(folder), data)
        logger.info('少一字节用例完成')

    def test_zero_hotel_report_is_exportable_and_limited(self):
        # /* ===== 步骤3：零酒店报告；数据源：hotels=[]；操作：1) 只有表头 2) 上限同样生效 ===== */
        logger.info('开始零酒店用例')
        with tempfile.TemporaryDirectory() as folder:
            write(folder, report(hotels=False))
            data = read_all(folder)
            rows = list(csv.reader(io.StringIO(data.decode('utf-8-sig'))))
            self.assertEqual(len(rows), 1)          # 只有表头
            self.assertEqual(read_all(folder, limit=len(data)), data)
            with patch.object(hotel_list_export, 'MAX_CSV_BYTES', len(data) - 1):
                with self.assertRaisesRegex(ValueError, '酒店搜索结果 CSV 超过可导出的体积'):
                    open_hotel_list_csv(folder, NAME)
        logger.info('零酒店用例完成')

    def test_newlines_and_json_columns_survive_at_the_limit(self):
        # /* ===== 步骤4：换行与 JSON 列；数据源：含换行的酒店名；操作：1) 行数不串 2) JSON 列可解析 ===== */
        logger.info('开始换行与 JSON 列用例')
        with tempfile.TemporaryDirectory() as folder:
            write(folder, report())
            data = read_all(folder)
            rows = list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]['name'], HOTEL)
            self.assertEqual(json.loads(rows[0]['visible_filters_json']), ['欢迎度排序', '免费取消,含早"餐"'])
        logger.info('换行与 JSON 列用例完成')


if __name__ == '__main__':
    unittest.main()