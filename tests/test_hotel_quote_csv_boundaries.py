"""酒店房型报价 CSV 的边界回归：特殊字符、公式样式、超限与错误来源。

离线：只在临时目录里写报告与读取导出流，不访问网络/设备/真实采集数据。
报告结构复用 tests/test_app_hotel_snapshot.py 里的格式（pages[].quotes + room_cards + name）。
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
REPORT_NAME = 'app-hotel-' + 'a' * 32 + '.json'
DIGEST = 'b' * 64


def quote(**fields):
    base = {'quote_kind': 'room_starting', 'room_title': '锦华高级房-双床', 'price_display': '¥489'}
    base.update(fields)
    return base


def make_report(name='长白山 万达, 度假区 "主楼"\n第二行', quotes=None):
    return {
        'source_method': 'android_hotel_detail_snapshot',
        'name': name,
        'room_cards': [],
        'pages': [{
            'raw_hash': DIGEST,
            'captured_at': '2026-12-17T00:00:00Z',
            'quotes': quotes if quotes is not None else [quote()],
        }],
    }


def write_report(folder, payload):
    path = Path(folder) / REPORT_NAME
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    return path


def read_rows(folder):
    with open_hotel_quote_csv(folder, REPORT_NAME) as stream:
        try:
            return list(csv.DictReader(io.StringIO(stream.read().decode('utf-8-sig'))))
        finally:
            # 3.1 调用方负责关闭返回的流；关掉后不能再读。
            stream.close()


class SpecialCharacterTests(unittest.TestCase):
    def test_special_characters_round_trip_without_column_shift(self):
        # /* ===== 步骤1：中文/逗号/引号/换行；数据源：酒店名与房型名；操作：1) 原样读回 2) 列不串位 ===== */
        logger.info('开始特殊字符往返用例')
        tricky = '行政 套房,A "B"\n第二行'
        payload = make_report(name='长白山 万达, 度假区 "主楼"\n第二行',
                              quotes=[quote(room_title=tricky, price_display='¥1,234',
                                            terms='免费取消｜含双早', payment_labels='在线付｜到店付')])
        with tempfile.TemporaryDirectory() as folder:
            write_report(folder, payload)
            rows = read_rows(folder)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        # 1.1 列数必须与表头一致：少一列就说明换行或逗号把行拆开了。
        self.assertEqual(set(row), set(COLUMNS))
        self.assertEqual(row['hotel_name'], '长白山 万达, 度假区 "主楼"\n第二行')
        self.assertEqual(row['room_title'], tricky)
        self.assertEqual(row['price_display'], '¥1,234')
        self.assertEqual(row['terms'], '免费取消｜含双早')
        # 1.3 后面的列没有被前面的引号/换行顶偏。
        self.assertEqual(row['payment_labels'], '在线付｜到店付')
        self.assertEqual(row['quote_kind'], 'room_starting')
        self.assertEqual(row['screen'], '1')
        self.assertEqual(row['ui_sha256'], DIGEST)
        logger.info('特殊字符往返用例完成')

    def test_formula_style_text_is_escaped_as_plain_text(self):
        # /* ===== 步骤2：公式样式；数据源：含前导空白的 = / + / @；操作：1) 加单引号前缀 2) 其余原样 ===== */
        logger.info('开始公式样式用例')
        values = ['  =1+1', ' +cmd', '\t@SUM(A1)', '-1+2']
        quotes = [quote(room_title=value, price_display=value) for value in values]
        with tempfile.TemporaryDirectory() as folder:
            write_report(folder, make_report(quotes=quotes))
            rows = read_rows(folder)
        self.assertEqual(len(rows), len(values))
        for row, original in zip(rows, values):
            # 2.1 前导单引号让表格软件按文本处理；去掉前缀后内容一字不差。
            self.assertTrue(row['room_title'].startswith("'"), row['room_title'])
            self.assertEqual(row['room_title'][1:], original)
            self.assertEqual(row['price_display'][1:], original)
        logger.info('公式样式用例完成')


class RejectionTests(unittest.TestCase):
    def test_oversized_report_is_rejected_and_left_untouched(self):
        # /* ===== 步骤3：超过体积上限；数据源：临时收紧 MAX_REPORT_BYTES；操作：1) 明确拒绝 2) 原文件不变 ===== */
        logger.info('开始超限用例')
        with tempfile.TemporaryDirectory() as folder:
            path = write_report(folder, make_report())
            before = path.read_bytes()
            with patch.object(hotel_quote_export, 'MAX_REPORT_BYTES', 10):
                with self.assertRaisesRegex(ValueError, '超过可导出的体积'):
                    open_hotel_quote_csv(folder, REPORT_NAME)
            self.assertEqual(path.read_bytes(), before)
        logger.info('超限用例完成')

    def test_wrong_source_method_is_rejected_and_left_untouched(self):
        # /* ===== 步骤4：来源不对；数据源：网页评论报告冒充房型报告；操作：1) 明确拒绝 2) 原文件不变 ===== */
        logger.info('开始错误来源用例')
        payload = make_report()
        payload['source_method'] = 'public_comment_api'
        with tempfile.TemporaryDirectory() as folder:
            path = write_report(folder, payload)
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, '不是有效的手机酒店房型报告'):
                with open_hotel_quote_csv(folder, REPORT_NAME):
                    pass
            self.assertEqual(path.read_bytes(), before)
        logger.info('错误来源用例完成')

    def test_stream_is_closed_after_use(self):
        # /* ===== 步骤5：流关闭；数据源：正常报告；操作：1) 退出 with 后 closed=True ===== */
        logger.info('开始流关闭用例')
        with tempfile.TemporaryDirectory() as folder:
            write_report(folder, make_report())
            with open_hotel_quote_csv(folder, REPORT_NAME) as stream:
                self.assertFalse(stream.closed)
                stream.read()
            self.assertTrue(stream.closed)
        logger.info('流关闭用例完成')


if __name__ == '__main__':
    unittest.main()