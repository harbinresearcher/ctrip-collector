"""酒店房型报价导出的三处校验：分页必须是对象、页面时间戳不能空白、room_starting 必须有房型名。

变异测试发现这三处全量用例都没盯住：
- 分页里混入字符串 → 不再得到干净的「分页资料无效」，而是后面抛属性错误；
- `captured_at` 只有空格 → 仍被当作有效证据导出；
- `room_starting` 缺 `room_title` → 仍被当成一条报价。
"""
import csv
import io
import json
import logging
import tempfile
import unittest
from pathlib import Path

from hotel_quote_export import open_hotel_quote_csv

logger = logging.getLogger(__name__)
NAME = 'app-hotel-' + 'a' * 32 + '.json'
DIGEST = 'c' * 64
CAPTURED = '2026-12-17T00:00:00Z'
QUOTE = {'quote_kind': 'room_starting', 'room_title': '锦华高级房-双床', 'price_display': '¥489'}


def report(pages):
    return {'source_method': 'android_hotel_detail_snapshot', 'name': '长白山万达锦华度假酒店',
            'room_cards': [], 'pages': pages}


def page(**overrides):
    base = {'raw_hash': DIGEST, 'captured_at': CAPTURED, 'quotes': [dict(QUOTE)]}
    base.update(overrides)
    return base


def export(payload):
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / NAME).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        with open_hotel_quote_csv(folder, NAME) as stream:
            try:
                return list(csv.DictReader(io.StringIO(stream.read().decode('utf-8-sig'))))
            finally:
                stream.close()


class QuoteEvidenceTests(unittest.TestCase):
    def test_normal_page_still_exports(self):
        # /* ===== 步骤0：基线；数据源：一页一条报价；操作：1) 正常导出 ===== */
        logger.info('开始基线用例')
        rows = export(report([page()]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['room_title'], '锦华高级房-双床')
        logger.info('基线用例完成')

    def test_non_mapping_page_is_refused_cleanly(self):
        # /* ===== 步骤1：分页不是对象；数据源：pages=['oops']；操作：1) 明确拒绝 2) 不是属性错误 ===== */
        logger.info('开始分页形态用例')
        with self.assertRaisesRegex(ValueError, '分页资料无效'):
            export(report(['oops']))
        logger.info('分页形态用例完成')

    def test_blank_captured_at_is_refused(self):
        # /* ===== 步骤2：时间戳只有空格；数据源：captured_at='   '；操作：1) 不当作有效证据 ===== */
        logger.info('开始空白时间戳用例')
        with self.assertRaisesRegex(ValueError, '报价或页面证据无效'):
            export(report([page(captured_at='   ')]))
        logger.info('空白时间戳用例完成')

    def test_room_starting_without_room_title_is_refused(self):
        # /* ===== 步骤3：缺房型名；数据源：room_starting 只有价格；操作：1) 不当作一条报价 ===== */
        logger.info('开始缺房型名用例')
        quote = {'quote_kind': 'room_starting', 'price_display': '¥489'}
        with self.assertRaisesRegex(ValueError, '报价或页面证据无效'):
            export(report([page(quotes=[quote])]))
        logger.info('缺房型名用例完成')


if __name__ == '__main__':
    unittest.main()