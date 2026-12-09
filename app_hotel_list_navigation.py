"""Open one selected, currently visible hotel and verify the resulting detail page."""

import hashlib
import re
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

from app_hotel_list import APP, hotel_card_nodes, hotel_list_view, hotel_pressable, is_ad, read_hotel, read_query, visible_nodes
from app_hotel_snapshot import HotelManualAction, HotelNameMismatch, check_hotel_access, parse_hotel_snapshot
from core import bounds
from hotel_list_export import read_hotel_list_report
from runner import AndroidReadinessError
from sight_review_navigation import tap
from sight_snapshot import inside_detail


LOCATION_FIELDS = ('distance_display', 'nearby_display')
DETAIL_READS = 12
DATE_DISPLAY = re.compile(r'(\d{1,2})月(\d{1,2})日-(\d{1,2})月(\d{1,2})日')


def prepare_hotel_list_target(output, reference, name):
    if not isinstance(reference, dict) or set(reference) != {'file', 'row'} or type(reference['row']) is not int:
        raise ValueError('请选择酒店搜索报告中的一张卡片')
    try:
        report = read_hotel_list_report(output, reference['file'])
    except OSError as exc:
        raise ValueError('找不到这份酒店搜索报告，请重新读取列表') from exc
    return hotel_list_target(report, reference['file'], reference['row'], name)


def hotel_list_target(report, filename, row, name=None):
    hotels, query = report.get('hotels'), report.get('query')
    if not isinstance(hotels, list) or not 0 <= row < len(hotels) or not isinstance(hotels[row], dict):
        raise ValueError('酒店搜索报告中没有这张卡片')
    hotel = hotels[row]
    title = hotel.get('name')
    if not isinstance(title, str) or not 1 <= len(title) <= 100 or not title.strip() or (name is not None and title != name):
        raise ValueError('填写的酒店名称与已选卡片不同')
    if (not isinstance(query, dict) or not isinstance(query.get('location'), str) or not query['location'].strip()
            or not isinstance(query.get('stay_dates'), list) or len(query['stay_dates']) != 2
            or any(not isinstance(value, str) or not re.fullmatch(r'\d{2}-\d{2}', value) for value in query['stay_dates'])
            or not isinstance(query.get('room_guest_label'), str) or not query['room_guest_label'].strip()):
        raise ValueError('旧报告缺少地区、日期或房间人数，请重新读取列表')
    labels = {field: hotel[field] for field in LOCATION_FIELDS
              if isinstance(hotel.get(field), str) and hotel[field].strip()}
    if not labels:
        raise ValueError('列表没有展示可用于核对的酒店位置，请直接打开详情后读取')
    return {'file': filename, 'row': row, 'name': title, 'query': query, 'location_labels': labels}


def read_frame(device, stop, *, check_windows=False):
    if stop.is_set():
        raise InterruptedError('已停止打开酒店详情')
    device.ensure_foreground()
    timestamp = datetime.now(timezone(timedelta(hours=8))).isoformat()
    xml = device.snapshot(include_window_bounds=True) if check_windows else device.snapshot()
    device.ensure_foreground()
    if stop.is_set():
        raise InterruptedError('已停止打开酒店详情')
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError('无法读取当前携程页面，请重新打开酒店列表') from exc
    check_hotel_access(root)
    foreign = [node for node in root if node.get('package') != APP]
    if foreign:
        for node in foreign:
            root.remove(node)
        xml = ET.tostring(root, encoding='unicode')
    return xml, timestamp, root, [bounds(node) for node in foreign if node.get('visible-to-user') != 'false']


def opening_card(root, target, name, overlays):
    if len(root) != 1 or root[0].get('package') != APP:
        raise ValueError('当前酒店列表上可能有浮层，请关掉后重试')
    page, scroller = hotel_list_view(root)
    query = read_query(page, target['query']['location'])
    if query != target['query']:
        raise ValueError('酒店搜索条件已变化，请重新读取列表')
    choices = [(card, hotel) for card in hotel_card_nodes(scroller)
               if (hotel := read_hotel(card)) and hotel['name'] == name]
    if len(choices) != 1:
        raise ValueError('当前屏未找到唯一同名酒店，请让目标卡片完整可见或直接打开详情')
    card, hotel = choices[0]
    if is_ad(card) or any(hotel.get(key) != value for key, value in target['location_labels'].items()):
        raise ValueError('酒店卡片的位置或广告状态发生变化，请重新读取列表')
    action = hotel_pressable(card)
    title = next((child for child in action if child.get('package') == APP), None)
    if (action.get('clickable') != 'true' or action.get('enabled') != 'true' or title is None
            or not inside_detail(card, scroller) or not inside_detail(title, scroller)
            or not inside_detail(title, action)):
        raise ValueError('酒店标题未完整显示或当前无法点击，请调整列表位置')
    if competing_tap_target(root[0], title, overlays):
        raise ValueError('酒店标题可能被其他控件遮挡，请关掉浮层后重试')
    return title, hotel


def competing_tap_target(window, title, overlays):
    left, top, right, bottom = bounds(title)
    x, y = (left + right) // 2, (top + bottom) // 2
    if any(left <= x < right and top <= y < bottom for left, top, right, bottom in overlays):
        return True
    parents = {child: parent for parent in window.iter('node') for child in parent}
    ancestors = {title}
    parent = parents.get(title)
    while parent is not None:
        ancestors.add(parent)
        parent = parents.get(parent)
    return any(left <= x < right and top <= y < bottom
               for node in visible_nodes(window) if node not in ancestors and node.get('clickable') == 'true'
               for left, top, right, bottom in (bounds(node),))


def verify_detail_context(detail, query, hotel):
    matching_location = []
    if (distance := hotel.get('distance_display')) and distance == detail.get('distance_display'):
        matching_location.append('distance_display')
    if nearby := hotel.get('nearby_display', '').removeprefix('近'):
        nearby = re.sub(r'\W+', '', nearby).casefold()
        address = re.sub(r'\W+', '', detail['address_text']).casefold()
        if len(nearby) >= 3 and nearby in address:
            matching_location.append('nearby_in_address')
    if not matching_location:
        raise ValueError('详情页位置与列表无法核对，请确认酒店后重试')
    detail_count = (detail.get('review_display') or {}).get('count_text', '')
    list_count = hotel.get('review_count_display', '')
    full_detail_count = re.fullmatch(r'([0-9][0-9,]*)条', detail_count)
    full_list_count = re.fullmatch(r'([0-9][0-9,]*)点评', list_count)
    if full_detail_count and full_list_count:
        if full_detail_count[1].replace(',', '') != full_list_count[1].replace(',', ''):
            raise ValueError('详情页与列表的精确点评数不一致，请核对酒店后重试')
    dates = DATE_DISPLAY.fullmatch(detail.get('stay_dates_visible', ''))
    if dates:
        actual = [f'{int(dates[1]):02}-{int(dates[2]):02}', f'{int(dates[3]):02}-{int(dates[4]):02}']
        if actual != query['stay_dates']:
            raise ValueError('详情页的日期与列表不同，请核对日期后重试')
    return matching_location


def open_hotel_from_list(device, stop, target, name, *, list_frame=None):
    xml, timestamp, root, overlays = (list_frame if list_frame is not None
                                      else read_frame(device, stop, check_windows=True))
    title, hotel = opening_card(root, target, name, overlays)
    evidence = {'source_report': target['file'], 'hotel_row': target['row'] + 1,
                'list_ui_sha256': hashlib.sha256(xml.encode('utf-8')).hexdigest(),
                'list_captured_at': timestamp, 'query': target['query'],
                'location_labels': target['location_labels'],
                'current_review_count_display': hotel.get('review_count_display')}
    tap(device, title, stop)
    verified = None
    for attempt in range(DETAIL_READS):
        try:
            xml, timestamp, root, _ = read_frame(device, stop)
        except AndroidReadinessError as exc:
            if exc.state != 'focus_unknown':
                raise
            current = None
        else:
            try:
                current = parse_hotel_snapshot(xml, name) if len(root) == 1 and root[0].get('package') == APP else None
            except (HotelNameMismatch, HotelManualAction):
                raise
            except ValueError:
                current = None
        verified = None
        if current and current.get('address_text'):
            matches = verify_detail_context(current, target['query'], hotel)
            room_ready = bool(current['room_cards'])
            verified = (xml, timestamp, current), dict(evidence, matching_location=matches, rooms_visible=room_ready)
            if room_ready:
                return verified
        if attempt + 1 < DETAIL_READS and stop.wait(0.45):
            raise InterruptedError('已停止打开酒店详情')
    if verified is not None:
        return verified
    raise ValueError('未核对到酒店详情及完整可见地址，请打开详情顶部后重试')


def is_original_list(root, query):
    if len(root) != 1 or root[0].get('package') != APP:
        return False
    try:
        page, _ = hotel_list_view(root)
    except ValueError:
        return False
    if read_query(page, query['location']) != query:
        raise ValueError('酒店搜索条件已变化，请在模拟器恢复原搜索条件')
    return True


def return_to_hotel_list(device, stop, query, previous):
    frame = read_frame(device, stop, check_windows=True)
    xml, _, root, _ = frame
    if is_original_list(root, query):
        return frame
    if len(root) != 1 or root[0].get('package') != APP:
        raise ValueError('请关掉浮层并回到原酒店搜索列表')
    visible_hash = hashlib.sha256(xml.encode('utf-8')).hexdigest()
    if visible_hash != previous['pages'][-1]['raw_hash']:
        detail = parse_hotel_snapshot(xml, previous['name'])
        if not detail.get('address_text') or detail['address_text'] != previous['address_text']:
            raise ValueError('未确认仍是刚采过的酒店，请回到原搜索列表')
    device.ensure_foreground()
    if stop.is_set():
        raise InterruptedError('已停止返回酒店列表')
    device.run('shell', 'input', 'keyevent', 'KEYCODE_BACK')
    for attempt in range(DETAIL_READS):
        try:
            frame = read_frame(device, stop, check_windows=True)
        except AndroidReadinessError as exc:
            if exc.state != 'focus_unknown':
                raise
        else:
            if is_original_list(frame[2], query):
                return frame
        if attempt + 1 < DETAIL_READS and stop.wait(0.45):
            raise InterruptedError('已停止返回酒店列表')
    raise ValueError('未确认已返回原酒店搜索列表，请在模拟器恢复后继续')
