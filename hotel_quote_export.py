"""Export the visible hotel quotes in a saved App detail report."""

import csv
import io
import json
import re
from tempfile import SpooledTemporaryFile

from workbench_result_files import open_hotel_report


STAY_FIELDS = ('stay_dates_visible', 'stay_nights_visible')
ROOM_FIELDS = ('bed_text', 'area_text', 'occupancy_text', 'floor_text')
OFFER_FIELDS = ('comparison_price_display', 'offer_label_display', 'discount_display')
QUOTE_KINDS = ('hotel_starting', 'room_starting', 'sale_package')
COLUMNS = ('hotel_name', 'source_report', 'evidence_scope', 'screen', 'captured_at', 'ui_sha256', *STAY_FIELDS,
           'quote_kind', 'room_title', *ROOM_FIELDS, 'package_title', 'price_display', *OFFER_FIELDS,
           'terms', 'benefits', 'payment_labels')
MAX_REPORT_BYTES = 8 * 1024 * 1024


def is_quote(row):
    if not isinstance(row, dict) or row.get('quote_kind') not in QUOTE_KINDS:
        return False
    kind = row['quote_kind']
    required = {'hotel_starting': ('price_display',), 'room_starting': ('room_title', 'price_display'),
                'sale_package': ('room_title', 'package_title')}[kind]
    return all(isinstance(row.get(field), str) and row[field].strip() for field in required)


def quote_observations(snapshot):
    quotes = []
    if price := snapshot.get('hotel_starting_price'):
        quotes.append({'quote_kind': 'hotel_starting', 'price_display': price})
    for room in snapshot['room_cards']:
        identity = {'room_title': room['title'], **{key: room[key] for key in ROOM_FIELDS if key in room}}
        for offer in room.get('offer_displays', []):
            quotes.append(dict(identity, quote_kind='room_starting', price_display=offer['starting_price_display'],
                               **{key: offer[key] for key in OFFER_FIELDS if key in offer}))
        for package in room.get('sale_packages', []):
            benefits = '｜'.join(f"{row['text']}（{row['count_label']}）" for row in package.get('benefits', []))
            quotes.append(dict(identity, quote_kind='sale_package', package_title=package['title'],
                               price_display=package.get('price_display'), terms='｜'.join(package.get('terms', [])),
                               benefits=benefits, payment_labels='｜'.join(package.get('payment_labels', [])),
                               **{key: package[key] for key in OFFER_FIELDS if key in package}))
    return quotes


def quote_rows(report, filename):
    base = {'hotel_name': report['name'], 'source_report': filename}
    pages = report.get('pages', [])
    if not isinstance(pages, list) or any(not isinstance(page, dict) for page in pages):
        raise ValueError('房型报告的分页资料无效')
    if not any('quotes' in page for page in pages):
        legacy = dict(base, evidence_scope='legacy_aggregate', captured_at=report.get('captured_at'),
                      **{key: report.get(key) for key in STAY_FIELDS})
        yield from ({**quote, **legacy} for quote in quote_observations(report))
        return
    for screen, page in enumerate(pages, 1):
        digest = page.get('raw_hash')
        quotes = page.get('quotes')
        captured_at = page.get('captured_at')
        if (not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)
                or not isinstance(captured_at, str) or not captured_at.strip()
                or not isinstance(quotes, list) or not all(map(is_quote, quotes))):
            raise ValueError('房型报告的报价或页面证据无效')
        observation = dict(base, evidence_scope='screen_observation', screen=screen, ui_sha256=digest,
                           captured_at=captured_at, **{key: page.get(key) for key in STAY_FIELDS})
        yield from ({**quote, **observation} for quote in quotes)


def csv_cell(value):
    # 列表/字典以前直接落成空单元格：酒店列表的 visible_filters 是个列表，
    # 于是「筛选条件」这一列在每份导出里都是空的。这里统一序列化，字符串才走公式转义。
    if isinstance(value, str):
        return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value
    if value is None:
        return ''
    if isinstance(value, (list, tuple, dict)):
        text = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
        return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) else text
    if isinstance(value, (int, float, bool)):
        return value
    return str(value)


def open_hotel_quote_csv(output, filename):
    with open_hotel_report(output, filename) as source:
        raw = source.read(MAX_REPORT_BYTES + 1)
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError('房型报告超过可导出的体积')
    try:
        report = json.loads(raw)
        if (not isinstance(report, dict) or report.get('source_method') != 'android_hotel_detail_snapshot'
                or not isinstance(report.get('name'), str) or not report['name'].strip()
                or not isinstance(report.get('room_cards'), list)):
            raise ValueError('不是有效的手机酒店房型报告')
        lines = io.StringIO(newline='')
        writer = csv.writer(lines)
        writer.writerow(COLUMNS)
        for row in quote_rows(report, filename):
            writer.writerow([csv_cell(row.get(key)) for key in COLUMNS])
    except (AttributeError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError('房型报告中的报价资料无效') from exc
    stream = SpooledTemporaryFile(max_size=4 * 1024 * 1024)
    try:
        stream.write(lines.getvalue().encode('utf-8-sig'))
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise
