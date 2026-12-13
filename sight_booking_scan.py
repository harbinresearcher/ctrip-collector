"""Collect currently visible products from a verified Android sight booking page."""

import csv
import hashlib
import io
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from subprocess import SubprocessError
from tempfile import SpooledTemporaryFile
from xml.etree import ElementTree as ET

from core import bounds
from hotel_quote_export import MAX_REPORT_BYTES, csv_cell
from sight_review_navigation import (
    HOME_GUIDE, SightManualAction, app_nodes, compact_address, detail_loading, home_search, manual_prompt_visible,
    read_screen, search_editor, tap_sight_search_result, wait_for,
)
from sight_snapshot import APP, MODERN_TABS, bounded_labels, inside_detail, modern_tour_cards, parse_sight_snapshot, ticket_cards
from workbench_result_files import open_output_file


SOURCE = 'android_sight_booking_scan'
REPORT_FILE = re.compile(r'sight-booking-[0-9a-f]{32}\.json')
MAX_SCREENS = 20
QUICK_FILTERS = 'tkt_sightdetail_quick_view_sight_detail'
QUICK_ITEM = 'tkt_sightdetail_quick_fl_view_sight_detail'
TOUR_FILTERS = 'ta_qucik_filter'
MAP_MARKER = 'gs_spotdetail_view_map_button'
ITEM_KINDS = ('admission_display', 'ticket', 'tour')
COLUMNS = ('sight_name', 'sight_address', 'source_report', 'screen', 'captured_at', 'ui_sha256',
           'visible_filters', 'confirmed_filters', 'tour_filters', 'catalog_object_ref', 'item_kind', 'title', 'category',
           'display_price', 'booking_conditions', 'badges', 'sold_label', 'struck_price', 'discount_label')
PRODUCT_COLUMNS = COLUMNS[COLUMNS.index('item_kind'):]
SCROLL_CLASSES = {'android.widget.HorizontalScrollView', 'android.widget.ScrollView'}


class ManualBookingAction(SightManualAction):
    pass


def selection_marked(node):
    return node.get('selected') == 'true' or node.get('checked') == 'true'


def booking_filters(filter_row):
    visible = []
    confirmed = []
    for node in filter_row.iter('node'):
        if not re.fullmatch(r'货架筛选项-[0-9]+', node.get('resource-id', '')) or not inside_detail(node, filter_row):
            continue
        markers = [child for child in node if child.get('resource-id') == QUICK_ITEM and inside_detail(child, node)]
        if len(markers) != 1:
            continue
        for label_node, label in bounded_labels(node):
            if bounds(label_node) != bounds(markers[0]):
                continue
            visible.append(label)
            if selection_marked(node) or selection_marked(label_node):
                confirmed.append(label)
    return list(dict.fromkeys(visible)), list(dict.fromkeys(confirmed))


def swipe_in_product_area(scroller, product_top, overlay_bounds):
    left, top, right, bottom = bounds(scroller)
    if (scroller.get('scrollable') != 'true' or bottom - product_top < 170 or right - left < 400):
        return None
    blockers = [bounds(node) for node in scroller.iter('node')
                if node is not scroller and inside_detail(node, scroller)
                and node.get('class') in SCROLL_CLASSES]
    blockers += overlay_bounds
    preferred = min((bottom - top) * 15 // 100, 350)
    for position in (67, 55, 79):
        x = left + (right - left) * position // 100
        segments = [(product_top + 22, bottom - 26)]
        for x1, y1, x2, y2 in blockers:
            if not x1 <= x < x2:
                continue
            trimmed = []
            for lo, hi in segments:
                if hi <= y1 or lo >= y2:
                    trimmed.append((lo, hi))
                else:
                    if lo < y1:
                        trimmed.append((lo, y1 - 10))
                    if y2 < hi:
                        trimmed.append((y2 + 10, hi))
            segments = trimmed
        lo, hi = max(segments, key=lambda part: part[1] - part[0], default=(0, 0))
        if hi - lo >= 120:
            end = max(lo, hi - preferred)
            return str(x), str(hi), str(x), str(end), '510'
    return None


def booking_screen(xml, name):
    root = ET.fromstring(xml)
    foreign = [node for node in root if node.tag == 'window-overlay']
    for node in foreign:
        root.remove(node)
    if foreign:
        xml = ET.tostring(root, encoding='unicode')
    digest = hashlib.sha256(xml.encode('utf-8')).hexdigest()
    if len(root) != 1 or root[0].get('package') != APP:
        raise ValueError('请在没有浮层时打开景点预订页')
    window = root[0]
    if window.get('visible-to-user') == 'false':
        raise ValueError('景点预订页当前不可见')
    pruned = False
    for parent in window.iter('node'):
        for child in tuple(parent):
            if child.get('visible-to-user') == 'false':
                parent.remove(child)
                pruned = True
    nodes = [node for node in window.iter('node') if node.get('package') == APP]
    if manual_prompt_visible(window):
        raise ManualBookingAction('携程显示登录或验证提示或限制访问')
    report = parse_sight_snapshot(ET.tostring(root, encoding='unicode') if pruned else xml, name)
    if report.get('layout') != 'booking_review_nearby':
        raise ValueError('未识别到景点详情的预订栏')
    titles = [node for node in nodes if node.get('resource-id') == 'gs_spotdetail_view_name'
              and inside_detail(node, window)]
    filters = [node for node in nodes if node.get('resource-id') == QUICK_FILTERS and inside_detail(node, window)]
    if len(titles) != 1 or len(filters) != 1:
        raise ValueError('请保持景点标题和预订筛选栏可见')
    parents = {child: parent for parent in root.iter() for child in parent}
    header = parents[titles[0]]
    address = report.get('address_text')
    address_rows = [parents[node] for node in header.iter('node')
                    if node.get('resource-id') == MAP_MARKER and inside_detail(node, header)]
    if (not address or len(address_rows) != 1 or not inside_detail(address_rows[0], window)
            or address not in [label for _, label in bounded_labels(address_rows[0])]):
        raise ValueError('当前屏没有可核对的景点地址')
    filter_row = filters[0]
    visible, confirmed = booking_filters(filter_row)
    if not visible:
        raise ValueError('请保持景点预订筛选可见')
    # The same vertical pane must own the verified header and the product filters.
    scrollers = [node for node in nodes if node.get('class') == 'android.widget.ScrollView'
                 and inside_detail(node, window)
                 and titles[0] in node.iter() and filter_row in node.iter()]
    if len(scrollers) != 1:
        raise ValueError('无法核对景点预订列表所在区域')
    scroller = scrollers[0]
    tabs = [node for node in scroller.iter('node') if node.get('content-desc') in MODERN_TABS
            and node.get('clickable') == 'true' and inside_detail(node, scroller)]
    selected_tabs = {node.get('content-desc') for node in tabs if selection_marked(node)}
    if selected_tabs and selected_tabs != {'预订'}:
        raise ValueError('请切到景点预订栏')
    product_top = bounds(filter_row)[3]
    shelf = [node for node in scroller.iter('node') if inside_detail(node, scroller) and bounds(node)[1] >= product_top]
    tours_filters = list(dict.fromkeys(
        label for row in shelf if row.get('resource-id') == TOUR_FILTERS
        for _, label in bounded_labels(row) if any(char.isalnum() for char in label)
    ))
    blockers = [bounds(node) for node in foreign]
    blockers.extend(bounds(node) for node in nodes if node.get('resource-id') == 'gs_spotdetail_TGassistant_expo'
                    and inside_detail(node, window))
    gesture = swipe_in_product_area(scroller, product_top, blockers)
    items = [
        {'item_kind': 'admission_display', 'title': '门票概览', 'display_price': label}
        for label in report['price_texts']
    ]
    items.extend(dict(item, item_kind='ticket') for item in ticket_cards(shelf, parents, modern=True, include_offers=True))
    items.extend(dict(item, item_kind='tour') for item in modern_tour_cards(shelf, scroller))
    context = {'address': address, 'visible_filters': visible, 'confirmed_filters': confirmed}
    return context, items, digest, gesture, tours_filters


def open_sight_booking(device, name, address, stop):
    expected = compact_address(address)

    def confirmed_booking(root):
        try:
            context, *_ = booking_screen(ET.tostring(root, encoding='unicode'), name)
        except ManualBookingAction:
            raise
        except ValueError:
            return None
        if compact_address(context['address']) != expected:
            raise ValueError('App 景点地址与本地快照不符，请核对目标景点')
        return root

    start = read_screen(device, stop)
    if confirmed_booking(start) is not None:
        return 'already_open'
    entry = home_search(start)
    if entry is None and search_editor(start) is None:
        if not any(node.get('resource-id') == HOME_GUIDE for node in app_nodes(start)):
            raise ValueError('请打开携程首页，或让目标景点名称和地址在预订页上可见')
        entry = wait_for(device, stop, home_search, '携程首页搜索框未加载，请稍后重试')
    tap_sight_search_result(device, stop, entry, name, expected, require_full_search_address=True,
                           require_exact_name=True)
    wait_for(device, stop, confirmed_booking, '未核对到目标景点的预订栏，请在 App 打开后重试', loading=detail_loading)
    return 'opened_from_search'


def capture_sight_booking(device, output, name, stop, *, max_pages, emit, catalog=None, filename=None):
    if type(max_pages) is not int or not 1 <= max_pages <= MAX_SCREENS:
        raise ValueError('景点预订页读取屏数须为 1 至 20')
    output = Path(output).resolve()
    filename = filename if filename is not None else f'sight-booking-{uuid.uuid4().hex}.json'
    if not isinstance(filename, str) or not REPORT_FILE.fullmatch(filename):
        raise ValueError('景点预订报告文件名无效')
    path = output / filename
    if path.exists() or path.is_symlink():
        raise ValueError('这份景点预订报告已存在')
    temporary = path.with_suffix('.part')
    report = None
    hashes, product_keys = set(), set()
    known_tour_filters = []
    unchanged = 0
    reason = 'screen_limit'

    def save():
        output.mkdir(parents=True, exist_ok=True)
        try:
            temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    for index in range(1, max_pages + 1):
        if stop.is_set():
            reason = 'cancelled'
            break
        try:
            device.ensure_foreground()
            timestamp = datetime.now(timezone(timedelta(hours=8))).isoformat()
            xml = device.snapshot(include_window_bounds=True)
            device.ensure_foreground()
            if stop.is_set():
                reason = 'cancelled'
                break
            context, items, digest, gesture, tour_filters = booking_screen(xml, name)
            if catalog is not None and compact_address(context['address']) != compact_address(catalog['address']):
                if report is None:
                    raise ValueError('App 景点地址与本地快照不符，请核对目标景点')
                reason = 'context_changed'
                break
        except ManualBookingAction:
            if report is None:
                raise
            reason = 'requires_manual_action'
            break
        except (ValueError, ET.ParseError):
            if report is None:
                raise
            reason = 'context_unverified'
            break
        except (OSError, RuntimeError, SubprocessError):
            if report is None:
                raise
            reason = 'device_unavailable'
            break
        if report is None:
            report = {'source_method': SOURCE, 'source': 'ctrip_android_ui', 'name': name,
                      'captured_at': timestamp, 'context': context, 'screens': [], 'complete': False,
                      'report_file': str(path), 'max_pages': max_pages}
            if catalog is not None:
                report.update(catalog_object_ref=catalog['object_ref'], catalog_evidence=catalog['file'],
                              sight_navigation=catalog['navigation'])
                if 'batch_id' in catalog:
                    report['booking_batch_id'] = catalog['batch_id']
        if context != report['context'] or (known_tour_filters and tour_filters and tour_filters != known_tour_filters):
            reason = 'context_changed'
            break
        if tour_filters:
            known_tour_filters = tour_filters
        if digest in hashes:
            reason = 'repeated_screen'
            break
        hashes.add(digest)
        old_count = len(product_keys)
        product_keys.update(json.dumps(item, ensure_ascii=False, sort_keys=True) for item in items)
        unchanged = 0 if old_count != len(product_keys) else unchanged + 1
        report['screens'].append({'index': index, 'captured_at': timestamp, 'raw_hash': digest, 'items': items,
                                  'tour_filters': tour_filters})
        report.update(status='running', reason='reading_screens')
        save()
        emit(f'已保存景点预订页第 {index} 屏 · {len(items)} 条展示')
        if index == max_pages:
            break
        if unchanged >= 2:
            reason = 'no_new_products'
            break
        if gesture is None:
            reason = 'scroll_unverified'
            break
        try:
            device.ensure_foreground()
            if stop.is_set():
                reason = 'cancelled'
                break
            device.run('shell', 'input', 'swipe', *gesture)
            if stop.wait(0.65):
                reason = 'cancelled'
                break
        except (OSError, RuntimeError, SubprocessError):
            reason = 'device_unavailable'
            break
    if report is None:
        return {'reason': 'cancelled', 'complete': False}
    report.update(status='partial', reason=reason)
    save()
    return report


def read_sight_booking(output, filename):
    if not isinstance(filename, str) or not REPORT_FILE.fullmatch(filename):
        raise ValueError('景点预订报告文件名无效')
    root = Path(output).resolve()
    with open_output_file(root, root / filename) as source:
        raw = source.read(MAX_REPORT_BYTES + 1)
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError('景点预订报告超过可导出的体积')
    try:
        report = json.loads(raw)
    except RecursionError as exc:
        raise ValueError('景点预订报告无效') from exc
    if not isinstance(report, dict) or report.get('source_method') != SOURCE:
        raise ValueError('无效的景点预订报告')
    return report


def labels_cell(value):
    if isinstance(value, list):
        value = '｜'.join(label for label in value if isinstance(label, str))
    return csv_cell(value)


def open_sight_booking_csv(output, filename):
    report = read_sight_booking(output, filename)
    return booking_csv(COLUMNS, booking_rows(report, filename))


def booking_rows(report, filename):
    context = report.get('context')
    screens = report.get('screens')
    name = report.get('name')
    if (not isinstance(context, dict) or not isinstance(context.get('address'), str)
            or not isinstance(screens, list) or not 1 <= len(screens) <= MAX_SCREENS
            or not isinstance(name, str) or not name.strip()):
        raise ValueError('景点预订报告内容无效')
    for index, screen in enumerate(screens, 1):
        if (not isinstance(screen, dict) or type(screen.get('index')) is not int or screen['index'] != index
                or not isinstance(screen.get('raw_hash'), str) or not re.fullmatch('[0-9a-f]{64}', screen['raw_hash'])
                or not isinstance(screen.get('captured_at'), str) or not isinstance(screen.get('items'), list)):
            raise ValueError('景点预订报告的逐屏证据无效')
        evidence = (name, context['address'], filename, index, screen['captured_at'], screen['raw_hash'],
                    context.get('visible_filters'), context.get('confirmed_filters'), screen.get('tour_filters'),
                    report.get('catalog_object_ref'))
        for item in screen['items']:
            if not isinstance(item, dict) or item.get('item_kind') not in ITEM_KINDS or not item.get('title'):
                raise ValueError('景点预订报告的票品内容无效')
            yield [labels_cell(value) for value in (*evidence, *(item.get(key) for key in PRODUCT_COLUMNS))]


def booking_csv(columns, rows):
    stream = SpooledTemporaryFile(max_size=4 * 1024 * 1024)
    wrapper = io.TextIOWrapper(stream, encoding='utf-8-sig', newline='')
    try:
        writer = csv.writer(wrapper)
        writer.writerow(columns)
        for row in rows:
            writer.writerow(row)
            if wrapper.tell() > 64 * 1024 * 1024:
                raise ValueError('景点预订 CSV 超过可导出的体积')
        wrapper.detach()
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise
