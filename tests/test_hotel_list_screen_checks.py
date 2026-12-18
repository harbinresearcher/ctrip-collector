"""酒店列表逐屏记录的两处校验：screens_seen 越界、每屏卡片数与 hotel_rows 长度必须一致。

变异测试发现：把「screens_seen 必须在 1..屏数之间」或「len(hotel_rows) == hotel_cards」
去掉，全量用例仍然全绿——越界会在后面变成 KeyError，卡片数不符会静默少列/多列。
"""
import csv
import io
import json
import logging
import tempfile
import unittest
from pathlib import Path

from hotel_list_export import open_hotel_list_csv

logger = logging.getLogger(__name__)
NAME = 'app-hotel-list-' + 'a' * 32 + '.json'
DIGEST = 'b' * 64
CAPTURED = '2026-12-17T00:00:00Z'


def report(*, screens_seen=(1,), hotel_cards=1, hotel_rows=(0,)):
    return {
        'source_method': 'android_hotel_list_snapshot',
        'captured_at': CAPTURED,
        'query': {'location': '抚松(白山)', 'stay_dates': ['10-18', '10-19'], 'room_guest_label': '1间1人',
                  'visible_filters': [], 'confirmed_quick_filters': []},
        'hotels': [{'name': '长白山万达锦华度假酒店', 'screens_seen': list(screens_seen)}],
        'screens': [{'index': 1, 'hotel_cards': hotel_cards, 'hotel_rows': list(hotel_rows),
                     'raw_hash': DIGEST, 'captured_at': CAPTURED}],
    }


def export(payload):
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / NAME).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        with open_hotel_list_csv(folder, NAME) as stream:
            try:
                return list(csv.DictReader(io.StringIO(stream.read().decode('utf-8-sig'))))
            finally:
                stream.close()


class ScreenCheckTests(unittest.TestCase):
    def test_normal_report_still_exports(self):
        # /* ===== 步骤0：基线；数据源：1 屏 1 卡片；操作：1) 正常导出 ===== */
        logger.info('开始基线用例')
        rows = export(report())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['screen'], '1')
        logger.info('基线用例完成')

    def test_screen_index_out_of_range_is_refused_cleanly(self):
        # /* ===== 步骤1：屏号越界；数据源：screens_seen=[99]；操作：1) 明确拒绝 2) 不是 KeyError ===== */
        logger.info('开始越界屏号用例')
        with self.assertRaisesRegex(ValueError, '逐屏记录无效'):
            export(report(screens_seen=(99,)))
        logger.info('越界屏号用例完成')

    def test_empty_screens_seen_is_refused(self):
        # /* ===== 步骤2：空 screens_seen；数据源：[]；操作：1) 明确拒绝 ===== */
        logger.info('开始空 screens_seen 用例')
        with self.assertRaisesRegex(ValueError, '逐屏记录无效'):
            export(report(screens_seen=()))
        logger.info('空 screens_seen 用例完成')

    def test_card_count_must_match_hotel_rows_length(self):
        # /* ===== 步骤3：卡片数不符；数据源：hotel_cards=2 但只有 1 条 row；操作：1) 明确拒绝 ===== */
        logger.info('开始卡片数不符用例')
        with self.assertRaisesRegex(ValueError, '逐屏记录无效'):
            export(report(hotel_cards=2, hotel_rows=(0,)))
        logger.info('卡片数不符用例完成')

    def test_hotel_listed_on_screen_that_does_not_reference_it_is_refused(self):
        # /* ===== 步骤4：归属不符；数据源：hotel 自称出现在第 1 屏但该屏未引用它；操作：1) 明确拒绝 ===== */
        logger.info('开始归属不符用例')
        payload = report()
        payload['hotels'].append({'name': '另一家酒店', 'screens_seen': [1]})
        with self.assertRaisesRegex(ValueError, '逐屏记录无效'):
            export(payload)
        logger.info('归属不符用例完成')


if __name__ == '__main__':
    unittest.main()