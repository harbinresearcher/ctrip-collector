"""Export App hotel search cards with their saved screen and query context."""

import csv
import io
import json
import re
from pathlib import Path
from tempfile import SpooledTemporaryFile

from app_hotel_list import SOURCE
from hotel_quote_export import MAX_REPORT_BYTES, csv_cell
from workbench_result_files import open_output_file


REPORT_NAME = re.compile(r'app-hotel-list-[a-f0-9]{32}\.json')
MAX_CSV_BYTES = 32 * 1024 * 1024
COLUMNS = ('name', 'location', 'check_in_visible', 'check_out_visible', 'room_guest_label', 'keyword_label',
           'visible_filters', 'confirmed_quick_filters', 'starting_price_display', 'comparison_price_display',
           'offer_label_display', 'discount_display', 'score_display', 'review_grade_label',
           'review_count_display', 'favorites_count_display', 'distance_display', 'nearby_display',
           'tagline_display', 'amenity_labels', 'ranking_display', 'source_report', 'evidence_scope',
           'report_started_at', 'screen', 'position_in_screen', 'captured_at', 'ui_sha256', 'screens_seen')
# 供科研处理的原始列表：末尾追加两列紧凑 JSON，旧列的可读「｜」格式保持不变。
JSON_COLUMNS = ('visible_filters_json', 'confirmed_quick_filters_json')
CSV_COLUMNS = (*COLUMNS, *JSON_COLUMNS)
JSON_SOURCES = dict(zip(JSON_COLUMNS, ('visible_filters', 'confirmed_quick_filters')))


def hotel_list_rows(report, name):
    query, hotels, screens = (report.get(key) for key in ('query', 'hotels', 'screens'))
    if (not isinstance(query, dict) or not isinstance(query.get('location'), str) or not query['location'].strip()
            or not isinstance(hotels, list) or any(not isinstance(hotel, dict)
                or not isinstance(hotel.get('name'), str) or not hotel['name'].strip() for hotel in hotels)
            or not isinstance(screens, list) or any(not isinstance(screen, dict) for screen in screens)):
        raise ValueError('酒店搜索结果报告无效')
    dates = query.get('stay_dates')
    context = {key: query.get(key) for key in ('location', 'room_guest_label', 'keyword_label',
                                               'visible_filters', 'confirmed_quick_filters')}
    if isinstance(dates, list) and len(dates) == 2:
        context.update(check_in_visible=dates[0], check_out_visible=dates[1])
    context.update(source_report=name, report_started_at=report.get('captured_at'))
    if not any('hotel_rows' in screen for screen in screens):
        for hotel in hotels:
            yield dict(hotel, **context, evidence_scope='legacy_aggregate', screen=None,
                       position_in_screen=None, captured_at=None, ui_sha256=None)
        return
    for hotel in hotels:
        seen = hotel.get('screens_seen')
        if (not isinstance(seen, list) or not seen
                or any(type(index) is not int or not 1 <= index <= len(screens) for index in seen)):
            raise ValueError('酒店搜索结果的逐屏记录无效')
    expected_by_screen = {index: set() for index in range(1, len(screens) + 1)}
    for ref, hotel in enumerate(hotels):
        for index in hotel['screens_seen']:
            expected_by_screen[index].add(ref)
    for expected_index, screen in enumerate(screens, 1):
        references, digest = screen.get('hotel_rows'), screen.get('raw_hash')
        index, count, captured_at = (screen.get(key) for key in ('index', 'hotel_cards', 'captured_at'))
        if (type(index) is not int or index != expected_index or not isinstance(digest, str)
                or not re.fullmatch('[0-9a-f]{64}', digest) or not isinstance(captured_at, str) or not captured_at.strip()
                or not isinstance(references, list) or type(count) is not int or len(references) != count
                or any(type(ref) is not int for ref in references) or set(references) != expected_by_screen[index]):
            raise ValueError('酒店搜索结果的逐屏记录无效')
        evidence = dict(context, evidence_scope='screen_observation', screen=expected_index,
                        captured_at=captured_at, ui_sha256=digest)
        for position, ref in enumerate(references, 1):
            yield dict(hotels[ref], **evidence, position_in_screen=position)


def list_cell(value):
    if isinstance(value, list):
        value = '｜'.join(str(item) for item in value if isinstance(item, str) or type(item) is int)
    return csv_cell(value)


def json_list_cell(value):
    # /* ===== 步骤4.2：原始列表列；数据源：报告里的列表字段；操作：1) 紧凑 JSON 2) 缺失或空值留空 ===== */
    # 4.2.1 只有列表才序列化：显式空列表写 `[]`，缺失或 null 留空串，两者因此可区分。
    # 4.2.2 JSON 文本以 `[` 开头，不会触发公式防护；元素里的「｜」「"」「,」由 json.loads 还原，不做二次拼接。
    if not isinstance(value, list):
        return ''
    return csv_cell(json.dumps(value, ensure_ascii=False, separators=(',', ':')))


def read_hotel_list_report(output, name):
    if not isinstance(name, str) or not REPORT_NAME.fullmatch(name):
        raise ValueError('酒店搜索结果报告文件名无效')
    with open_output_file(output, Path(output).resolve() / name) as source:
        raw = source.read(MAX_REPORT_BYTES + 1)
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError('酒店搜索结果报告超过可导出的体积')
    try:
        report = json.loads(raw)
    except RecursionError as exc:
        raise ValueError('酒店搜索结果报告无效') from exc
    if not isinstance(report, dict) or report.get('source_method') != SOURCE:
        raise ValueError('酒店搜索结果报告来源无效')
    return report


def check_size(wrapper):
    # /* ===== 步骤4.3：体积检查；数据源：已写入的文本流；操作：1) 超上限即报错 ===== */
    # 4.3.1 tell() 会先刷出缓冲区，所以这里看到的是已写入的字节位置；表头与每一行都要过这一关。
    if wrapper.tell() > MAX_CSV_BYTES:
        raise ValueError('酒店搜索结果 CSV 超过可导出的体积')


def open_hotel_list_csv(output, name):
    report = read_hotel_list_report(output, name)
    stream = SpooledTemporaryFile(max_size=4 * 1024 * 1024)
    wrapper = io.TextIOWrapper(stream, encoding='utf-8-sig', newline='')
    try:
        writer = csv.writer(wrapper)
        writer.writerow(CSV_COLUMNS)
        # 表头本身也计入体积：零酒店的报告只有表头，之前完全不受上限约束。
        check_size(wrapper)
        for row in hotel_list_rows(report, name):
            cells = [list_cell(row.get(key)) for key in COLUMNS]
            cells += [json_list_cell(row.get(JSON_SOURCES[column])) for column in JSON_COLUMNS]
            writer.writerow(cells)
            check_size(wrapper)
        wrapper.detach()
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise
