"""Collect hotel search cards shown in the Android app with their query context."""
import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from subprocess import TimeoutExpired
from xml.etree import ElementTree as ET

from app_hotel_snapshot import HotelManualAction, check_hotel_access, one
from core import bounds
from sight_guide import app_nodes, text
from sight_snapshot import APP, inside_detail, unique_value, visible_detail_node


SOURCE = 'android_hotel_list_snapshot'
SEARCH = 'htl_searchComponent_csearch_'
FILTER = 'htl_searchComponent_cfilter_filter_bar_'
CARD = 'htl_hotelCard_card_hotel_list_normal_card_'
PRESSABLE = 'htl_hotelCard_card_hotel_pressable_'
NUMBER = r'[0-9][0-9,]*(?:\.[0-9]+)?[万千]?\+?'
AMOUNT = re.compile(r'[0-9]+(?:\.[0-9]{1,2})?')
REVIEW_SCORE = re.compile(r'(?:[0-4]\.[0-9]|5\.0)')
REVIEW_COUNT = re.compile(fr'({NUMBER}点评)(?:\s*·\s*({NUMBER}收藏))?')
RANKING_LABEL = re.compile(r'(?:全球|中国)[0-9]{1,3}[^酒店]{1,22}酒店')
TEXT_VIEW = 'android.widget.TextView'


class QueryMismatch(ValueError):
    pass


def visible_nodes(branch):
    if visible_detail_node(branch):
        yield branch
        for child in branch:
            yield from visible_nodes(child)


def labels(branch):
    return [word for node in visible_nodes(branch) if inside_detail(node, branch)
            and (word := text(node)) and any(char.isalnum() for char in word)]


def read_query(page, expected_location):
    nodes = [node for node in visible_nodes(page) if inside_detail(node, page)]
    location, stay, guests, keywords = (
        one(node for node in nodes if node.get('resource-id') == SEARCH + key)
        for key in ('search_bar_ihzbch', 'search_bar_ucegnm', 'search_bar_wzfxnk', 'keyword_search_view_msxzyf')
    )
    region = one(labels(location)) if location is not None else None
    if not region or region.removesuffix('.') != expected_location.removesuffix('.'):
        raise QueryMismatch('酒店列表搜索地区与所填名称不一致，请核对搜索栏')
    dates = labels(stay) if stay is not None else []
    dates = dates if len(dates) == 2 and all(re.fullmatch(r'[0-9]{2}-[0-9]{2}', date) for date in dates) else []
    occupancy = ''.join(labels(guests)) if guests is not None else ''
    occupancy = occupancy if re.fullmatch(r'[0-9]+间[0-9]+人', occupancy) else None
    filters = [word for node in nodes if node.get('resource-id', '').startswith(FILTER) for word in labels(node)]
    selected = [word for node in nodes if node.get('resource-id') == 'htl_x_comp_filter_list_card_exposure'
                and any(child.get('selected') == 'true' or child.get('checked') == 'true'
                        for child in visible_nodes(node) if inside_detail(child, node))
                for word in labels(node)]
    return {'location': region, 'stay_dates': dates, 'room_guest_label': occupancy,
            'keyword_label': unique_value(labels(keywords)) if keywords is not None else None,
            'visible_filters': filters, 'confirmed_quick_filters': selected}


def price_row(parts, content):
    if not all(node.get('class') == TEXT_VIEW and inside_detail(node, content) for node in parts):
        return False
    rectangles = [bounds(node) for node in parts]
    lefts, tops, _, bottoms = zip(*rectangles)
    return max(tops) < min(bottoms) and all(left < following for left, following in zip(lefts, lefts[1:]))


def offer_prices(children, content):
    offers = []
    for index in range(len(children) - 2):
        price_nodes = children[index:index + 3]
        if not price_row(price_nodes, content):
            continue
        symbol, amount, suffix = map(text, price_nodes)
        if symbol not in {'¥', '￥'} or not AMOUNT.fullmatch(amount) or suffix != '起':
            continue
        comparison = None
        if index >= 2:
            previous = children[index - 2:index]
            old_symbol, old_amount = map(text, previous)
            if old_symbol == symbol and AMOUNT.fullmatch(old_amount) and price_row(previous, content):
                _, top, right, bottom = bounds(previous[1])
                x, y1, _, y2 = bounds(price_nodes[0])
                if right <= x and max(top, y1) < min(bottom, y2):
                    comparison = symbol + old_amount
        offers.append((symbol + amount + suffix, comparison))
    return one(offers) or (None, None)


def card_features(children, content):
    features = {}
    ranking = unique_value(
        label for row in children if inside_detail(row, content)
        and any(node.get('class') == 'android.widget.ImageView' for node in row)
        for node in row if inside_detail(node, row) and RANKING_LABEL.fullmatch(label := text(node))
    )
    if ranking:
        features['ranking_display'] = ranking
    # The archived layout places the tagline and chip row immediately after the location row.
    candidates = []
    for location, tagline, chips in zip(children, children[1:], children[2:]):
        if (not all(inside_detail(node, content) for node in (location, tagline, chips))
                or not any(text(node).startswith('距') and inside_detail(node, location) for node in location)
                or tagline.get('class') != TEXT_VIEW or not (description := text(tagline))):
            continue
        chip_groups = [node for node in chips if node.get('class') == 'android.view.ViewGroup']
        if len(chip_groups) < 2 or len(chip_groups) != len(chips):
            continue
        tags = []
        for group in chip_groups:
            if not inside_detail(group, chips):
                continue
            if tag := one(text(node) for node in group if node.get('class') == TEXT_VIEW
                          and inside_detail(node, group) and text(node)):
                tags.append(tag)
        if tags:
            candidates.append((description, list(dict.fromkeys(tags))))
    if display := one(candidates):
        features['tagline_display'], features['amenity_labels'] = display
    return features


def hotel_pressable(card):
    return one(node for node in visible_nodes(card) if node.get('resource-id', '').startswith(PRESSABLE))


def read_hotel(card):
    content = hotel_pressable(card)
    if content is None:
        return None
    children = [node for node in content if node.get('package') == APP]
    title = children[0] if children else None
    if title is None or title.get('class') != TEXT_VIEW or not inside_detail(title, content):
        return None
    name = text(title).replace('\ufffc', '').strip()
    if not 2 <= len(name) <= 100 or not any(char.isalpha() for char in name):
        return None
    _, card_top, _, _ = bounds(content)
    _, title_top, _, title_bottom = bounds(title)
    if not 0 < title_top - card_top <= title_bottom - title_top:
        return None
    direct = [text(node) for node in children if inside_detail(node, content)]
    score = unique_value(word for word in direct if REVIEW_SCORE.fullmatch(word))
    count = one(match for word in direct if (match := REVIEW_COUNT.fullmatch(word)))
    grade = None
    if score and count:
        grade = unique_value(text(label) for left, label, right in zip(children, children[1:], children[2:])
                             if text(left) == score and text(right) == count[0]
                             and label.get('class') == TEXT_VIEW and inside_detail(label, content)
                             and bounds(left)[1] == bounds(label)[1] == bounds(right)[1]
                             and re.fullmatch(r'[\u4e00-\u9fff]{1,8}', text(label)))
    price, comparison = offer_prices(children, content)
    words = labels(content)
    offer = one(node for node in visible_nodes(content) if inside_detail(node, content)
                and node.get('resource-id', '').startswith('htl_hotelCard_card_hotel_price_info_'))
    offers = labels(offer) if offer is not None else []
    fields = {'name': name, 'score_display': score, 'review_grade_label': grade,
              'review_count_display': count[1] if count else None,
              'favorites_count_display': count[2] if count else None,
              'distance_display': unique_value(word for word in words if re.fullmatch(r'距.+[0-9](?:\.[0-9]+)?(?:公里|千米|米)', word)),
              'nearby_display': unique_value(word for word in words if word.startswith('近')),
              'starting_price_display': price, 'comparison_price_display': comparison,
              'offer_label_display': '特惠一口价' if '特惠一口价' in offers else None,
              'discount_display': unique_value(word for word in offers if re.fullmatch(r'优惠[0-9]+(?:\.[0-9]{1,2})?', word)),
              **card_features(children, content)}
    return {key: value for key, value in fields.items() if value is not None}


def hotel_list_view(root):
    page = one(node for window in root for node in app_nodes(window)
               if node.get('resource-id') == 'hotel_list_page_view_root')
    if page is None:
        raise ValueError('未识别到携程酒店搜索列表，请先打开酒店搜索结果')
    scroller = one(node for node in app_nodes(page)
                   if node.get('class') == 'android.widget.ScrollView'
                   and any(card.get('resource-id', '').startswith(CARD) for card in app_nodes(node)))
    if scroller is None:
        raise ValueError('当前酒店列表未显示可识别的酒店卡片')
    return page, scroller


def hotel_card_nodes(scroller):
    return (node for node in app_nodes(scroller) if node.get('resource-id', '').startswith(CARD))


def is_ad(card):
    return any(text(node) == '广告' for node in app_nodes(card))


def parse_screen(xml):
    root = ET.fromstring(xml)
    check_hotel_access(root)
    page, scroller = hotel_list_view(root)
    hotels, advertised, unrecognized = [], 0, 0
    for card in hotel_card_nodes(scroller):
        if is_ad(card):
            advertised += 1
        elif hotel := read_hotel(card):
            hotels.append(hotel)
        else:
            unrecognized += 1
    return page, scroller, hotels, advertised, unrecognized


def swipe_results(device, scroller, stop):
    left, top, right, bottom = bounds(scroller)
    height = bottom - top
    if scroller.get('scrollable') != 'true' or right - left < 100 or height < 350:
        return False
    device.ensure_foreground()
    if stop.is_set():
        return False
    x = str((left + right) // 2)
    device.run('shell', 'input', 'swipe', x, str(top + height * 72 // 100),
               x, str(top + height * 23 // 100), '520')
    return True


def capture_hotel_list(device, output, location, stop, *, max_pages, emit):
    if type(max_pages) is not int or not 1 <= max_pages <= 20:
        raise ValueError('酒店列表读取屏数须为1至20')
    folder = Path(output)
    path = folder / f'app-hotel-list-{uuid.uuid4().hex}.json'
    temporary = path.with_suffix('.part')
    report = None
    seen = {}
    unchanged = 0

    def save():
        folder.mkdir(parents=True, exist_ok=True)
        try:
            temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    reason = 'page_limit'
    for index in range(1, max_pages + 1):
        if stop.is_set():
            reason = 'cancelled'
            break
        try:
            device.ensure_foreground()
            captured_at = datetime.now(timezone(timedelta(hours=8))).isoformat()
            xml = device.snapshot()
            device.ensure_foreground()
            if stop.is_set():
                reason = 'cancelled'
                break
            page, scroller, cards, ads, skipped = parse_screen(xml)
            if report is not None:
                # Preserve a successfully saved screen when the subsequent one changes or is unavailable.
                query = read_query(page, report['query']['location'])
                if query != report['query']:
                    reason = 'query_changed'
                    break
            else:
                query = read_query(page, location)
                report = {'source_method': SOURCE, 'status': 'running', 'query': query,
                          'report_file': str(path.resolve()), 'captured_at': captured_at,
                          'hotels': [], 'screens': [], 'complete': False,
                          'limitations': ['只包含已读取的搜索结果，排除明确标注广告的卡片。',
                                          '同样的展示记录合并，未核对平台酒店编号。价格为当时页面起价。']}
        except HotelManualAction:
            if report is None:
                raise
            reason = 'requires_manual_action'
            break
        except (ValueError, ET.ParseError) as exc:
            if report is None:
                raise
            reason = 'query_changed' if isinstance(exc, QueryMismatch) else 'page_unavailable'
            break
        except (OSError, RuntimeError, TimeoutExpired):
            if report is None:
                raise
            reason = 'device_unavailable'
            break
        previous = len(seen)
        screen_rows = []
        for card in cards:
            key = json.dumps(card, ensure_ascii=False, sort_keys=True)
            if key not in seen:
                seen[key] = len(report['hotels'])
                report['hotels'].append({**card, 'screens_seen': []})
            row_index = seen[key]
            screen_rows.append(row_index)
            screens = report['hotels'][row_index]['screens_seen']
            if not screens or screens[-1] != index:
                screens.append(index)
        unchanged = unchanged + 1 if previous == len(seen) else 0
        report['screens'].append({'index': index, 'captured_at': captured_at,
                                  'raw_hash': hashlib.sha256(xml.encode('utf-8')).hexdigest(),
                                  'hotel_cards': len(cards), 'advertised_cards': ads, 'unrecognized_cards': skipped,
                                  'hotel_rows': screen_rows})
        save()
        emit(f'已保存第 {index} 屏，累计 {len(seen)} 条酒店展示')
        if index == max_pages:
            break
        if not query['stay_dates'] or not query['room_guest_label']:
            reason = 'query_incomplete'
            break
        if unchanged >= 2:
            reason = 'no_new_cards'
            break
        try:
            if not swipe_results(device, scroller, stop):
                reason = 'cancelled' if stop.is_set() else 'not_scrollable'
                break
        except (OSError, RuntimeError, TimeoutExpired):
            reason = 'device_unavailable'
            break
        if stop.wait(0.65):
            reason = 'cancelled'
            break
    if report is None:
        return {'reason': reason, 'complete': False}
    report.update(status='partial', reason=reason)
    save()
    return report
