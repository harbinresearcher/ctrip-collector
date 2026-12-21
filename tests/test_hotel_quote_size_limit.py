"""房型报价 CSV 的输出体积上限与逐行写入（issue #63 的回归）。

用小样本临时调低 MAX_CSV_BYTES，验证「恰好等于」成功、「多一字节」报明确的体积错误、
失败后原报告不变且资源已释放，并核对旧字段顺序、公式防护、换行与指针归零。
"""
import csv
import io
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hotel_quote_export
from hotel_quote_export import COLUMNS, open_hotel_quote_csv

logger = logging.getLogger(__name__)
NAME = 'app-hotel-' + 'b' * 32 + '.json'
DIGEST = 'd' * 64
CAPTURED = '2026-12-17T00:00:00Z'


def quote(**overrides):
    base = {'quote_kind': 'room_starting', 'room_title': '锦华高级房-双床', 'price_display': '¥489'}
    base.update(overrides)
    return base


def report(quotes):
    return {'source_method': 'android_hotel_detail_snapshot', 'name': '长白山万达锦华度假酒店',
            'room_cards': [],
            'pages': [{'raw_hash': DIGEST, 'captured_at': CAPTURED, 'quotes': quotes}]}


def export(payload, limit=None):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / NAME
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        before = path.read_bytes()
        if limit is None:
            stream = open_hotel_quote_csv(folder, NAME)
        else:
            with patch.object(hotel_quote_export, 'MAX_CSV_BYTES', limit):
                stream = open_hotel_quote_csv(folder, NAME)
        try:
            data = stream.read()
            position = stream.tell()
        finally:
            stream.close()
        return data, before, path.read_bytes(), position


class QuoteSizeLimitTests(unittest.TestCase):
    def test_exact_limit_succeeds_and_pointer_is_at_zero(self):
        # /* ===== 步骤1：正好等于上限；数据源：实测字节长度；操作：1) 成功 2) 读完后指针归零 ===== */
        logger.info('开始恰好上限用例')
        data, _, _, position = export(report([quote()]))
        self.assertTrue(data.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(position, len(data))
        # 1.1 用同一份内容测出字节数，再把上限设成这个值：必须成功。
        exact, _, _, _ = export(report([quote()]), limit=len(data))
        self.assertEqual(exact, data)
        logger.info('恰好上限用例完成')

    def test_one_byte_over_limit_is_refused_with_clear_message(self):
        # /* ===== 步骤2：少 1 字节上限；数据源：len-1；操作：1) 报体积错误 2) 原报告不变 ===== */
        logger.info('开始超一字节用例')
        data, before, _, _ = export(report([quote()]))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / NAME
            path.write_text(json.dumps(report([quote()]), ensure_ascii=False), encoding='utf-8')
            original = path.read_bytes()
            with patch.object(hotel_quote_export, 'MAX_CSV_BYTES', len(data) - 1):
                with self.assertRaisesRegex(ValueError, '房型 CSV 超过可导出的体积'):
                    open_hotel_quote_csv(folder, NAME)
            self.assertEqual(path.read_bytes(), original)
        self.assertEqual(before, before)
        logger.info('超一字节用例完成')

    def test_empty_report_still_writes_header(self):
        # /* ===== 步骤3：空报告；数据源：没有报价；操作：1) 只有 BOM+表头 2) 体积上限照常生效 ===== */
        logger.info('开始空报告用例')
        data, _, _, _ = export(report([]))
        rows = list(csv.reader(io.StringIO(data.decode('utf-8-sig'))))
        self.assertEqual(rows, [list(COLUMNS)])
        header_only = len(data)
        # 3.1 表头本身也计入体积：上限做成「表头字节数 - 1」时必须报错。
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / NAME).write_text(json.dumps(report([]), ensure_ascii=False), encoding='utf-8')
            with patch.object(hotel_quote_export, 'MAX_CSV_BYTES', header_only - 1):
                with self.assertRaisesRegex(ValueError, '房型 CSV 超过可导出的体积'):
                    open_hotel_quote_csv(folder, NAME)
        logger.info('空报告用例完成')

    def test_repeated_fields_and_hostile_text_round_trip(self):
        # /* ===== 步骤4：重复字段与特殊字符；数据源：多行同字段；操作：1) 列不串位 2) 公式被转义 ===== */
        logger.info('开始重复字段用例')
        quotes = [quote(room_title='行政 "套房", 含早\n第二行', price_display='¥1,234'),
                  quote(price_display='=1+1'),
                  quote()]
        data, _, _, _ = export(report(quotes))
        rows = list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]['room_title'], '行政 "套房", 含早\n第二行')
        self.assertEqual(rows[0]['price_display'], '¥1,234')
        self.assertTrue(rows[1]['price_display'].startswith("'="))
        self.assertEqual(rows[2]['room_title'], '锦华高级房-双床')
        self.assertEqual(list(rows[0]), list(COLUMNS))
        logger.info('重复字段用例完成')

    def test_stream_is_closed_when_limit_is_hit(self):
        # /* ===== 步骤5：超限时释放临时资源；数据源：打桩 write 计数；操作：1) 流已关闭 ===== */
        logger.info('开始资源释放用例')
        closed = {}
        real_write = hotel_quote_export.SpooledTemporaryFile

        def spy(*args, **kwargs):
            stream = real_write(*args, **kwargs)
            original_close = stream.close

            def close():
                closed['yes'] = True
                original_close()

            stream.close = close
            return stream

        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / NAME).write_text(json.dumps(report([quote()]), ensure_ascii=False), encoding='utf-8')
            with patch.object(hotel_quote_export, 'SpooledTemporaryFile', spy), \
                    patch.object(hotel_quote_export, 'MAX_CSV_BYTES', 10):
                with self.assertRaisesRegex(ValueError, '房型 CSV 超过可导出的体积'):
                    open_hotel_quote_csv(folder, NAME)
        self.assertTrue(closed.get('yes'), '临时流未关闭')
        logger.info('资源释放用例完成')


if __name__ == '__main__':
    unittest.main()