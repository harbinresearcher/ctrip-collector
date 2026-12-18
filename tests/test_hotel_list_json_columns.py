"""#52：酒店列表 CSV 末尾两列原始 JSON；旧列的可读「｜」格式保持不变。

用真实 open_hotel_list_csv + csv.DictReader + json.loads 验证逐屏与旧汇总报告，
覆盖中文、引号、逗号、换行、元素本身含「｜」、空列表与缺字段，并确认原报告文件不被改动。
"""
import csv
import io
import json
import logging
import tempfile
import unittest
from pathlib import Path

from hotel_list_export import CSV_COLUMNS, JSON_COLUMNS, open_hotel_list_csv

logger = logging.getLogger(__name__)
NAME = 'app-hotel-list-' + 'c' * 32 + '.json'
DIGEST = 'd' * 64
CAPTURED = '2026-12-17T00:00:00Z'

HOSTILE = ['免费取消', '含早"餐"', '带,逗号', '换\n行', '本身含｜竖线', '=1+1']


def report(*, hotel_rows=True, filters=None, quick=None, drop_filters=False):
    query = {'location': '抚松(白山)', 'stay_dates': ['10-18', '10-19'], 'room_guest_label': '1间1人',
             'keyword_label': None,
             'visible_filters': HOSTILE if filters is None else filters,
             'confirmed_quick_filters': [] if quick is None else quick}
    if drop_filters:
        query.pop('visible_filters')
        query.pop('confirmed_quick_filters')
    hotels = [{'name': '长白山万达锦华度假酒店', 'amenity_labels': ['会员早餐', '亲子酒店'],
               'starting_price_display': '¥489起', 'screens_seen': [1, 2]},
              {'name': '长白山鲁能胜地瑞士酒店', 'starting_price_display': '¥592起', 'screens_seen': [1]}]
    screens = [
        {'index': 1, 'hotel_cards': 2, 'hotel_rows': [0, 1], 'raw_hash': DIGEST, 'captured_at': CAPTURED},
        {'index': 2, 'hotel_cards': 1, 'hotel_rows': [0], 'raw_hash': 'e' * 64, 'captured_at': CAPTURED},
    ]
    if not hotel_rows:
        for screen in screens:
            screen.pop('hotel_rows', None)
        screens = screens[:1]
        for hotel in hotels:
            hotel.pop('screens_seen', None)
    return {'source_method': 'android_hotel_list_snapshot', 'captured_at': CAPTURED,
            'query': query, 'hotels': hotels, 'screens': screens}


def export(payload):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / NAME
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        before = path.read_bytes()
        with open_hotel_list_csv(folder, NAME) as stream:
            try:
                data = stream.read()
            finally:
                stream.close()
        after = path.read_bytes()
        rows = list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))))
        return rows, before, after


class JsonColumnTests(unittest.TestCase):
    def test_headers_keep_old_order_and_append_two_columns(self):
        # /* ===== 步骤1：表头；数据源：逐屏报告；操作：1) 旧列顺序不变 2) 末尾两列 ===== */
        logger.info('开始表头用例')
        rows, _, _ = export(report())
        self.assertEqual(list(rows[0]), list(CSV_COLUMNS))
        self.assertEqual(JSON_COLUMNS, ('visible_filters_json', 'confirmed_quick_filters_json'))
        # 1.1 旧列仍是「｜」分隔的可读格式。
        self.assertTrue(rows[0]['visible_filters'].startswith('免费取消｜'))
        logger.info('表头用例完成')

    def test_hostile_values_round_trip_through_json(self):
        # /* ===== 步骤2：特殊字符；数据源：含引号逗号换行与竖线；操作：1) 旧列可读 2) JSON 原样还原 ===== */
        logger.info('开始特殊字符用例')
        rows, _, _ = export(report())
        for row in rows:
            self.assertEqual(json.loads(row['visible_filters_json']), HOSTILE)
            self.assertEqual(json.loads(row['confirmed_quick_filters_json']), [])
            # 2.1 旧列仍是「｜」拼接：元素本身含竖线时切分不可还原（这正是新增 JSON 列的理由），
            #     但拼接结果本身必须逐字包含每个元素原值，不能被二次转义或截断。
            self.assertEqual(row['visible_filters'], '｜'.join(HOSTILE))
            self.assertIn('本身含｜竖线', row['visible_filters'])
        logger.info('特殊字符用例完成')

    def test_empty_list_and_missing_field_are_distinguishable(self):
        # /* ===== 步骤3：空与缺；数据源：空列表 vs 无字段；操作：1) 空写 [] 2) 缺写空串 ===== */
        logger.info('开始空缺区分用例')
        empty_rows, _, _ = export(report(filters=[], quick=[]))
        missing_rows, _, _ = export(report(drop_filters=True))
        self.assertEqual(empty_rows[0]['visible_filters_json'], '[]')
        self.assertEqual(empty_rows[0]['confirmed_quick_filters_json'], '[]')
        self.assertEqual(missing_rows[0]['visible_filters_json'], '')
        self.assertEqual(missing_rows[0]['confirmed_quick_filters_json'], '')
        # 3.1 旧列在两种情况下都还是空单元格（保持兼容）。
        self.assertEqual(empty_rows[0]['visible_filters'], '')
        self.assertEqual(missing_rows[0]['visible_filters'], '')
        logger.info('空缺区分用例完成')

    def test_legacy_aggregate_report_gets_the_same_columns(self):
        # /* ===== 步骤4：旧汇总报告；数据源：无 hotel_rows；操作：1) 两列同样写入 2) 来源仍是 legacy ===== */
        logger.info('开始旧汇总用例')
        rows, _, _ = export(report(hotel_rows=False))
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row['evidence_scope'], 'legacy_aggregate')
            self.assertEqual(json.loads(row['visible_filters_json']), HOSTILE)
        logger.info('旧汇总用例完成')

    def test_report_file_is_not_modified(self):
        # /* ===== 步骤5：原报告不变；数据源：导出前后字节；操作：1) 逐字节相同 ===== */
        logger.info('开始原报告不变用例')
        _, before, after = export(report())
        self.assertEqual(before, after)
        logger.info('原报告不变用例完成')


if __name__ == '__main__':
    unittest.main()