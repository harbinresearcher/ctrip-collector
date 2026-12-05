"""Read priced cards in the native search suggestion list."""
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from subprocess import TimeoutExpired
from uuid import uuid4
from xml.etree import ElementTree as ET

from core import bounds
from sight_review_navigation import APP, MANUAL_PROMPTS, search_editor, text, visible_in


SOURCE = 'android_search_product_snapshot'
PRICE = re.compile(r'(?P<label>门票|参考价)?\s*(?P<currency>[¥￥])\s*(?P<amount>[0-9]+(?:\.[0-9]{1,2})?)'
                   r'\s*(?P<start>起)?(?:\s*[/／]\s*(?P<unit>人|晚|张|份|车|间))?')


def text_nodes(container, viewport):
    return [node for node in container.iter('node') if node.get('class') == 'android.widget.TextView'
            and text(node) and visible_in(node, viewport)]


def search_list(root, expected_query):
    editor = search_editor(root)
    if editor is None or text(editor) != expected_query:
        raise ValueError('携程搜索框未显示任务指定的关键词')
    window = root.find('node')
    parents = {child: parent for parent in root.iter() for child in parent}
    header = editor
    while header in parents and not any(text(node) == '搜索' and node.get('clickable') == 'true'
                                         for node in text_nodes(header, window)):
        header = parents[header]
    activity = parents.get(header)
    if activity is None or activity.get('package') != APP:
        raise ValueError('未识别到搜索建议的页面容器')
    lists = [(section, node) for section in activity if section is not header for node in section.iter('node')
             if node.get('class') == 'android.widget.ListView' and visible_in(node, window)
             and bounds(header)[3] <= bounds(node)[1]]
    if len(lists) != 1:
        raise ValueError('未识别到唯一的搜索建议列表')
    section, listing = lists[0]
    # The native screen draws its feedback button above the suggestion list.
    overlays = [bounds(node) for node in activity if node not in (header, section)
                and node.get('clickable') == 'true' and visible_in(node, window)
                and any(text(label) == '反馈' for label in text_nodes(node, window))]
    return listing, overlays


def overlaps(rect, other):
    return max(rect[0], other[0]) < min(rect[2], other[2]) and max(rect[1], other[1]) < min(rect[3], other[3])


def product_kind(title, price_label, details):
    if price_label == '门票':
        return 'ticket'
    if '包车' in title or '包车游' in details:
        return 'charter'
    if re.search(r'(?:[一二三四五六七八九十两0-9]+日游|跟团游)', title):
        return 'tour'
    if re.search(r'人工.{0,12}讲解|导游讲解', title):
        return 'guide'
    if re.search(r'民宿|旅宿|酒店|客栈', title):
        return 'lodging'
    return 'other'


def read_product(row, listing, overlays, index):
    if row.get('clickable') != 'true' or not visible_in(row, listing) or bounds(row)[3] == bounds(listing)[3]:
        return None
    headings = [(body, group) for body in row if body.get('class') == 'android.widget.LinearLayout'
                and visible_in(body, row) for group in body
                if group.get('class') == 'android.view.ViewGroup' and visible_in(group, body)]
    if len(headings) != 1:
        return None
    body, heading = headings[0]
    titles = [node for column in heading if column.get('class') == 'android.widget.RelativeLayout'
              and visible_in(column, heading) for node in text_nodes(column, column)]
    prices = [(node, match) for column in heading if column.get('class') == 'android.widget.LinearLayout'
              and visible_in(column, heading) for node in text_nodes(column, column)
              if (match := PRICE.fullmatch(text(node)))]
    if len(titles) != 1 or len(prices) != 1:
        return None
    title_node, (price_node, price) = titles[0], prices[0]
    x, y, r, b = bounds(title_node)
    px, py, pr, pb = bounds(price_node)
    if r > px or max(y, py) >= min(b, pb) or any(overlaps((px, py, pr, pb), box) for box in overlays):
        return None
    title = text(title_node)
    if title.endswith(('…', '...')):
        return None
    booking = None
    if match := re.fullmatch(r'(.+?)\s+(可订今日|可订明日)', title):
        title, booking = match.groups()
    details = [text(node) for section in body if section is not heading for node in text_nodes(section, body)
               if not any(overlaps(bounds(node), box) for box in overlays)]
    return {'kind': product_kind(title, price['label'], details), 'title': title,
            'display_price': text(price_node), 'price_amount': price['amount'], 'currency_symbol': price['currency'],
            'starting_from': bool(price['start']), 'reference_price': price['label'] == '参考价',
            'unit': price['unit'], 'booking_label': booking, 'details': details, 'visible_order': index}


def read_search_screen(xml, expected_query):
    root = ET.fromstring(xml)
    if any(node.get('package') == APP and text(node) in MANUAL_PROMPTS for node in root.iter('node')):
        raise ValueError('请先通过携程的登录或验证流程，再回到搜索输入页')
    listing, overlays = search_list(root, expected_query)
    products = [product for index, row in enumerate(listing, 1)
                if (product := read_product(row, listing, overlays, index))]
    return listing, overlays, products


def search_product_report(xml, expected_query, products):
    return {'source_method': SOURCE, 'query': expected_query, 'products': products,
            'scope': 'current_search_suggestion_screen', 'complete': False,
            'raw_hash': hashlib.sha256(xml.encode('utf-8')).hexdigest(),
            'limitations': ['仅当前搜索建议中有清晰展示价的条目。价格单位缺失时留空。',
                            '展示价与可订提示以采集时为准。未核对商品详情、结算价或库存。']}


def parse_search_products(xml, expected_query):
    _, _, products = read_search_screen(xml, expected_query)
    if not products:
        raise ValueError('当前搜索建议没有可核对的带价卡片')
    return search_product_report(xml, expected_query, products)


def scroll_path(listing, overlays):
    left, top, right, bottom = bounds(listing)
    height = bottom - top
    if listing.get('scrollable') != 'true' or height < 350:
        return None
    upper, lower = top + height * 23 // 100, top + height * 72 // 100
    open_ranges = []
    cursor = left
    for x1, y1, x2, y2 in sorted(overlays):
        if y1 <= lower and y2 >= upper and x1 < right and x2 > cursor:
            if x1 > cursor:
                open_ranges.append((cursor, x1))
            cursor = max(cursor, x2)
    open_ranges.append((cursor, right))
    x1, x2 = max(open_ranges, key=lambda interval: interval[1] - interval[0])
    if x2 - x1 < 100:
        return None
    x = str((x1 + x2) // 2)
    return x, str(lower), x, str(upper), '520'


def quote_identity(product):
    return tuple(tuple(value) if name == 'details' else value for name, value in product.items()
                 if name != 'visible_order')


def save_search_products(path, result):
    temporary = path.with_suffix('.part')
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def capture_search_products(device, output, expected_query, stop, *, max_pages=1):
    if type(max_pages) is not int or not 1 <= max_pages <= 20:
        raise ValueError('搜索建议读取屏数须为1至20')
    path = Path(output).resolve() / f'app-search-products-{uuid4().hex}.json'
    result = None
    gesture = None
    seen_screens = set()
    seen_quotes = {}
    reason = 'page_budget_reached'
    for number in range(1, max_pages + 1):
        try:
            if stop.is_set():
                raise InterruptedError('搜索建议读取已取消')
            if number > 1:
                if gesture is None:
                    reason = 'unscrollable'
                    break
                device.ensure_foreground()
                if stop.is_set():
                    raise InterruptedError('搜索建议读取已取消')
                device.run('shell', 'input', 'swipe', *gesture)
                if stop.wait(0.65):
                    raise InterruptedError('搜索建议读取已取消')
            device.ensure_foreground()
            captured_at = datetime.now(timezone.utc).isoformat()
            xml = device.snapshot()
            device.ensure_foreground()
            if stop.is_set():
                raise InterruptedError('搜索建议读取已取消')
            listing, overlays, products = read_search_screen(xml, expected_query)
        except (ValueError, ET.ParseError, OSError, RuntimeError, TimeoutExpired) as exc:
            if result is None:
                raise
            if isinstance(exc, InterruptedError) and stop.is_set():
                reason = 'cancelled'
            else:
                reason = 'partial_read_error'
                result['error'] = ('后续屏幕无法核对，已保留先前读取的结果。'
                                   + (str(exc) if isinstance(exc, ValueError) else ''))
            break
        if result is None:
            if max_pages == 1 and not products:
                raise ValueError('当前搜索建议没有可核对的带价卡片')
            result = search_product_report(xml, expected_query, [])
            if max_pages > 1:
                result['scope'] = 'current_search_suggestion_screens'
                result['limitations'][0] = '仅保存已读取屏幕上的清晰展示价。相同展示记录合并，未核对产品编号。'
            result.update(captured_at=captured_at, file=str(path), max_pages=max_pages,
                          pages=[], pages_read=0, reason='running')
        visible_rows = tuple(tuple(text(node) for node in text_nodes(row, row))
                             for row in listing if visible_in(row, listing))
        screen = (visible_rows, tuple(quote_identity(product) for product in products))
        if screen in seen_screens:
            reason = 'repeated_screen'
            break
        seen_screens.add(screen)
        for product in products:
            key = quote_identity(product) if max_pages > 1 else product['visible_order']
            if key not in seen_quotes:
                row = {**product, 'observations': []}
                seen_quotes[key] = row
                result['products'].append(row)
            seen_quotes[key]['observations'].append({'screen': number, 'visible_order': product['visible_order']})
        result['pages'].append({'screen': number, 'raw_hash': hashlib.sha256(xml.encode('utf-8')).hexdigest(),
                                'captured_at': captured_at, 'product_cards': len(products)})
        result['pages_read'] = len(result['pages'])
        if number < max_pages:
            save_search_products(path, result)
            gesture = scroll_path(listing, overlays)
    result['reason'] = reason
    save_search_products(path, result)
    return result
