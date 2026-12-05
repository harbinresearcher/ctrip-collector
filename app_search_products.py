"""Read priced cards in the native search suggestion list."""
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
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


def parse_search_products(xml, expected_query):
    root = ET.fromstring(xml)
    if any(node.get('package') == APP and text(node) in MANUAL_PROMPTS for node in root.iter('node')):
        raise ValueError('请先通过携程的登录或验证流程，再回到搜索输入页')
    listing, overlays = search_list(root, expected_query)
    products = [product for index, row in enumerate(listing, 1)
                if (product := read_product(row, listing, overlays, index))]
    if not products:
        raise ValueError('当前搜索建议没有可核对的带价卡片')
    return {'source_method': SOURCE, 'query': expected_query, 'products': products,
            'scope': 'current_search_suggestion_screen', 'complete': False,
            'raw_hash': hashlib.sha256(xml.encode('utf-8')).hexdigest(),
            'limitations': ['仅当前搜索建议中有清晰展示价的条目。价格单位缺失时留空。',
                            '展示价与可订提示以采集时为准。未核对商品详情、结算价或库存。']}


def capture_search_products(device, output, expected_query, stop):
    if stop.is_set():
        raise InterruptedError('搜索建议读取已取消')
    device.ensure_foreground()
    captured_at = datetime.now(timezone.utc).isoformat()
    xml = device.snapshot()
    device.ensure_foreground()
    result = parse_search_products(xml, expected_query)
    folder = Path(output).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'app-search-products-{uuid4().hex}.json'
    result.update(captured_at=captured_at, file=str(path))
    temporary = path.with_suffix('.part')
    try:
        temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        if stop.is_set():
            raise InterruptedError('搜索建议读取已取消')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return result
