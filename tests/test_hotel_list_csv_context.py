"""酒店列表 CSV 的筛选上下文与逐屏来源：只在临时目录里导出与回读，不接触真实数据。

参考 tests/test_app_hotel_list.py 的报告结构（query + hotels[].screens_seen + screens[].hotel_rows）
与 tests/test_csv_cell.py 的单元格预期。

两处已知缺陷按 #45 的「保留断言」要求写成 expectedFailure：
现状 `hotel_list_export.list_cell` 把列表用 `｜` 拼接，所以
  ① 用 json.loads 拿不回原列表；
  ② 空列表 `[]` 与「字段缺失」都导出成空串，无法区分。
最小复现见 PR 说明与 Issue #45 的评论。
"""
import csv
import io
import json
import logging
import tempfile
import unittest
from pathlib import Path

from hotel_list_export import COLUMNS, open_hotel_list_csv

logger = logging.getLogger(__name__)
NAME = 'app-hotel-list-' + 'c' * 32 + '.json'
DIGEST = 'd' * 64
CAPTURED = '2026-12-17T00:00:00Z'


def report(*, hotel_rows=True, filters=None, quick=None, hotels=None, screens=None):
    query = {'location': '抚松(白山)', 'stay_dates': ['10-18', '10-19'], 'room_guest_label': '1间1人',
             'keyword_label': None,
             'visible_filters': ['欢迎度排序', '免费取消,含早"餐"'] if filters is None else filters,
             'confirmed_quick_filters': [] if quick is None else quick}
    hotels = hotels or [{'name': '长白山万达锦华度假酒店', 'amenity_labels': ['会员早餐', '亲子酒店'],
                         'starting_price_display': '¥489起', 'screens_seen': [1]},
                        {'name': '长白山鲁能胜地瑞士酒店', 'starting_price_display': '¥592起',
                         'screens_seen': [1, 2]}]
    default_screens = [
        {'index': 1, 'hotel_cards': 2, 'hotel_rows': [0, 1], 'raw_hash': DIGEST, 'captured_at': CAPTURED},
        {'index': 2, 'hotel_cards': 1, 'hotel_rows': [1], 'raw_hash': 'e' * 64, 'captured_at': CAPTURED},
    ]
    screens = screens or default_screens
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
        (Path(folder) / NAME).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        with open_hotel_list_csv(folder, NAME) as stream:
            try:
                return list(csv.DictReader(io.StringIO(stream.read().decode('utf-8-sig'))))
            finally:
                stream.close()


class ScreenScopeTests(unittest.TestCase):
    def test_per_screen_rows_keep_context_and_are_not_shifted(self):
        # /* ===== 步骤1：逐屏报告；数据源：2 屏 3 行；操作：1) 列不串位 2) 来源字段逐屏正确 ===== */
        logger.info('开始逐屏上下文用例')
        rows = export(report())
        # 1.1 两屏合计 3 行（第 1 屏 2 张卡片，第 2 屏 1 张，同一酒店可重复出现）。
        self.assertEqual(len(rows), 3)
        self.assertEqual(set(rows[0]), set(COLUMNS))
        self.assertEqual([row['evidence_scope'] for row in rows], ['screen_observation'] * 3)
        self.assertEqual([row['screen'] for row in rows], ['1', '1', '2'])
        self.assertEqual([row['position_in_screen'] for row in rows], ['1', '2', '1'])
        self.assertEqual([row['ui_sha256'] for row in rows], [DIGEST, DIGEST, 'e' * 64])
        self.assertEqual([row['name'] for row in rows],
                         ['长白山万达锦华度假酒店', '长白山鲁能胜地瑞士酒店', '长白山鲁能胜地瑞士酒店'])
        # 1.2 上下文列在每一行都一样，且没有把后面的列顶偏。
        self.assertTrue(all(row['location'] == '抚松(白山)' for row in rows))
        self.assertTrue(all(row['check_in_visible'] == '10-18' and row['check_out_visible'] == '10-19'
                            for row in rows))
        self.assertTrue(all(row['room_guest_label'] == '1间1人' for row in rows))
        self.assertTrue(all(row['source_report'] == NAME for row in rows))
        self.assertTrue(all(row['report_started_at'] == CAPTURED for row in rows))
        self.assertEqual([row['amenity_labels'] for row in rows], ['会员早餐｜亲子酒店', '', ''])
        logger.info('逐屏上下文用例完成')

    def test_legacy_aggregate_rows_mark_the_scope(self):
        # /* ===== 步骤2：旧版汇总报告；数据源：没有 hotel_rows；操作：1) legacy_aggregate 2) 页面列留空 ===== */
        logger.info('开始旧版汇总用例')
        rows = export(report(hotel_rows=False))
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row['evidence_scope'] == 'legacy_aggregate' for row in rows))
        self.assertTrue(all(row['screen'] == '' and row['position_in_screen'] == ''
                            and row['ui_sha256'] == '' and row['captured_at'] == '' for row in rows))
        self.assertEqual([row['name'] for row in rows],
                         ['长白山万达锦华度假酒店', '长白山鲁能胜地瑞士酒店'])
        self.assertTrue(all(row['location'] == '抚松(白山)' for row in rows))
        logger.info('旧版汇总用例完成')

    def test_filter_text_with_commas_and_quotes_survives(self):
        # /* ===== 步骤3：特殊字符；数据源：带逗号引号的筛选项；操作：1) 文本往返不丢字符 ===== */
        logger.info('开始筛选文本用例')
        rows = export(report())
        self.assertTrue(all('含早"餐"' in row['visible_filters'] for row in rows))
        self.assertTrue(all(row['visible_filters'].startswith('欢迎度排序') for row in rows))
        logger.info('筛选文本用例完成')


class FilterEncodingTests(unittest.TestCase):
    def test_filters_round_trip_as_json_list(self):
        # /* ===== 步骤4：JSON 往返；数据源：可见筛选与快捷筛选；操作：1) json.loads 得到原列表 ===== */
        logger.info('开始筛选 JSON 往返用例')
        payload = report(filters=['欢迎度排序', '免费取消,含早"餐"'], quick=['含早餐'])
        rows = export(payload)
        for row in rows:
            self.assertEqual(json.loads(row['visible_filters']), ['欢迎度排序', '免费取消,含早"餐"'])
            self.assertEqual(json.loads(row['confirmed_quick_filters']), ['含早餐'])
        logger.info('筛选 JSON 往返用例完成')

    test_filters_round_trip_as_json_list = unittest.expectedFailure(test_filters_round_trip_as_json_list)

    def test_empty_and_missing_filters_are_distinguishable(self):
        # /* ===== 步骤5：空与缺；数据源：空列表 vs 无字段；操作：1) 两者可区分 ===== */
        logger.info('开始空缺区分用例')
        empty = export(report(filters=[], quick=[]))
        missing = report()
        missing['query'].pop('visible_filters')
        missing['query'].pop('confirmed_quick_filters')
        missing_rows = export(missing)
        self.assertEqual(json.loads(empty[0]['visible_filters']), [])
        self.assertEqual(json.loads(empty[0]['confirmed_quick_filters']), [])
        self.assertEqual(missing_rows[0]['visible_filters'], '')
        self.assertEqual(missing_rows[0]['confirmed_quick_filters'], '')
        logger.info('空缺区分用例完成')

    test_empty_and_missing_filters_are_distinguishable = unittest.expectedFailure(
        test_empty_and_missing_filters_are_distinguishable)


if __name__ == '__main__':
    unittest.main()