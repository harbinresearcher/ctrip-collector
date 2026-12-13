"""Extract visible sight facts without inferring inventory or object IDs."""
import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
import xml.etree.ElementTree as ET

from core import bounds

logger = logging.getLogger(__name__)
APP = 'ctrip.android.view'
BOOKING = {'可订今日', '可订明日', '有条件退', '不可退', '随时退', '无需取票'}
TICKET_BADGES = {'好评最多', '销量最高'}
MODERN_TABS = {'预订', '点评/笔记', '周边'}
TOUR_MARKERS = {'ctrip_dsthome_tktgs_card_card_expo', 'pkg_list_pkgexpos'}
TOUR_TYPE = re.compile(r'[一二三四五六七八九十两多0-9]+日游')
TOUR_BADGES = {'上门接送', '无购物', '无自费'}


def visible_words(node):
    return [text for child in node.iter('node') if child.get('package') == APP
            and (text := child.get('text', '').strip()) and any(char.isalnum() for char in text)]


def unique_value(values):
    unique = list(dict.fromkeys(values))
    return unique[0] if len(unique) == 1 else None


def ticket_title(card, parents, *, modern):
    arrows = [node for node in card.iter('node') if node.get('package') == APP
              and node.get('resource-id', '').endswith('-标题箭头')]
    if len(arrows) == 1:
        row = parents[arrows[0]]
        if modern:
            return unique_value(text for node, text in bounded_labels(row) if node in row)
        return unique_value(child.get('text', '').strip() for child in row
                            if child.get('package') == APP and child.get('text', '').strip()
                            and any(char.isalnum() for char in child.get('text', '')))
    if not modern or arrows:
        return None
    # Modern ticket titles are text siblings aligned with the ticket-content marker.
    titles = []
    for marker in card.iter('node'):
        if marker.get('resource-id') == 'ctrip_ticketcardcontent_expo' and inside_detail(marker, card):
            row = parents[marker]
            titles.extend(text for node, text in bounded_labels(row)
                          if node in row and node.get('class') == 'android.widget.TextView'
                          and bounds(node) == bounds(marker))
    return unique_value(titles)


def ticket_cards(nodes, parents, *, modern=False, include_offers=False):
    logger.info('开始提取景点页面可见票品卡片')
    cards = []
    seen = set()
    for action in nodes:
        if not action.get('resource-id', '').startswith('shelf-card-button-'):
            continue
        button = parents.get(action)
        card = parents.get(button)
        if card is None or button.get('package') != APP or card.get('package') != APP:
            continue
        # The title and action belong to the smallest card. Never borrow a price from its neighbours.
        title = ticket_title(card, parents, modern=modern)
        if modern and not title:
            # This layout groups the price and action inside a separate child of the ticket.
            body = parents.get(card)
            if visible_detail_node(body):
                card = body
                title = ticket_title(card, parents, modern=True)
        if not title or card in seen or (modern and not inside_detail(action, card)):
            continue
        seen.add(card)
        prices = []
        struck_prices = []
        for price in card.iter('node'):
            price_id = price.get('resource-id', '')
            value = price.get('text', '').strip()
            if price.get('package') != APP or not price_id.endswith('-price') or not re.fullmatch(r'[0-9]+(?:\.[0-9]{1,2})?', value):
                continue
            container = parents.get(price)
            if container is None or container.get('package') != APP or (modern and not inside_detail(price, card)):
                continue
            parts = {child.get('resource-id', ''): child.get('text', '').strip()
                     for child in container if child.get('package') == APP
                     and (not modern or inside_detail(child, card))}
            if 'shelf_card_price_container' not in parts:
                continue
            base = price_id.removesuffix('-price')
            currency, suffix = parts.get(base + '-currency'), parts.get(base + '-price-suffix', '')
            if currency in ('¥', '￥') and suffix in ('', '起'):
                prices.append(currency + value + suffix)
                if include_offers:
                    struck_prices.extend(child.get('text', '').strip() for child in container
                                         if child.get('package') == APP and inside_detail(child, card)
                                         and child.get('resource-id') == base + '-delete-price'
                                         and re.fullmatch(r'[¥￥][0-9]+(?:\.[0-9]{1,2})?', child.get('text', '').strip()))
        words = [text for _, text in bounded_labels(card)] if modern else visible_words(card)
        cards.append({'title': title, 'display_price': unique_value(prices),
                      'booking_conditions': list(dict.fromkeys(text for text in words if text in BOOKING)),
                      'badges': list(dict.fromkeys(text for text in words if text in TICKET_BADGES)),
                      'sold_label': unique_value(text for text in words if re.fullmatch(r'已售\s*[0-9]+(?:\.[0-9]+)?[万千]?\+?', text))})
        if include_offers:
            # Preserve the labels as shown. A crossed-out amount need not be a historical price.
            cards[-1]['struck_price'] = unique_value(struck_prices) if len(prices) == 1 else None
            cards[-1]['discount_label'] = unique_value(
                text for text in words if re.fullmatch(r'已优惠\s*[¥￥]?[0-9]+(?:\.[0-9]{1,2})?元?', text))
    logger.info('景点票品卡片提取完成：%s张', len(cards))
    return cards


def sight_header(nodes, parents, title_node):
    header = parents.get(title_node)
    if header is None or header.get('package') != APP:
        return {}
    fields = {}
    scores = []
    for node in header.iter('node'):
        count = node.get('text', '').strip()
        if node.get('package') != APP or not re.fullmatch(r'[0-9０-９,.]+[万千]?\+?条点评', count):
            continue
        container = parents.get(node)
        if container is None or container.get('package') != APP:
            continue
        labels = [child.get('text', '').strip() for child in container if child.get('package') == APP]
        score = unique_value(text for text in labels if re.fullmatch(r'[0-5](?:\.[0-9])?', text) and float(text) <= 5)
        if score and '/5' in labels:
            scores.append({'score_text': score, 'scale_text': '/5', 'count_text': count})
    if len(scores) == 1:
        fields['review_display'] = scores[0]
    rank = [text for node in header.iter('node') if node.get('package') == APP
            and node.get('resource-id') == 'c_spotdetail_ranking_view' for text in visible_words(node)]
    if rank:
        fields['ranking_labels'] = list(dict.fromkeys(rank))
    surrounding = parents.get(header)
    if surrounding is not None and surrounding.get('package') == APP:
        parent_sight = unique_value(text.split('：', 1)[1].strip() for node in surrounding
                                   if node.get('resource-id') == 'gs_spotdetail_top_father_tips_expo'
                                   for text in visible_words(node) if text.startswith('所属景区：'))
        if parent_sight:
            fields['parent_sight_name'] = parent_sight
    addresses = []
    for node in header.iter('node'):
        if node.get('package') == APP and node.get('resource-id') == 'gs_spotdetail_view_map_button':
            container = parents.get(node)
            if container is not None and container.get('package') == APP:
                for sibling in container:
                    if sibling is node or sibling.get('package') != APP:
                        continue
                    if any(child.get('package') == APP and child.get('resource-id') == 'gs_spotdetail_view_phone'
                           for child in sibling.iter('node')):
                        continue
                    addresses.extend(visible_words(sibling))
    if address := unique_value(addresses):
        fields['address_text'] = address
    return fields


def visible_detail_node(node):
    return (node is not None and node.get('package') == APP
            and node.get('visible-to-user') != 'false' and node.get('enabled') != 'false')


def inside_detail(node, container):
    if not visible_detail_node(node) or container is None:
        return False
    left, top, right, bottom = bounds(container)
    x1, y1, x2, y2 = bounds(node)
    return left <= x1 < x2 <= right and top <= y1 < y2 <= bottom


def bounded_labels(container):
    return [(node, text) for node in container.iter('node') if inside_detail(node, container)
            and (text := node.get('text', '').strip()) and any(char.isalnum() for char in text)]


def has_modern_detail_tabs(nodes, parents, title_node, window):
    if not inside_detail(title_node, window):
        return False
    for reviews_tab in nodes:
        if reviews_tab.get('content-desc') != '点评/笔记' or not inside_detail(reviews_tab, window):
            continue
        group = parents.get(reviews_tab)
        if not inside_detail(group, window):
            continue
        tabs = [label for child in group if child.get('clickable') == 'true'
                and inside_detail(child, group) and (label := child.get('content-desc')) in MODERN_TABS
                and [text for _, text in bounded_labels(child)] == [label]]
        if len(tabs) == len(MODERN_TABS) and set(tabs) == MODERN_TABS:
            return True
    return False


def modern_tour_cards(nodes, window):
    cards = []
    for card in nodes:
        if card.get('resource-id') not in TOUR_MARKERS or not inside_detail(card, window):
            continue
        labels = bounded_labels(card)
        title = unique_value(text for node, text in labels if node in card
                             and node.get('class') == 'android.widget.TextView'
                             and not re.match(r'^(?:月销|已售)\s*\d', text))
        if not title:
            continue
        # The generic shelf marker is reused by hotel cards. Require a visible tour type.
        category = unique_value(text for _, text in labels if TOUR_TYPE.fullmatch(text))
        if category is None and card.get('resource-id') == 'pkg_list_pkgexpos':
            match = TOUR_TYPE.search(title)
            category = match.group() if match else None
        if category is None:
            continue
        # When the bottom of the card cuts through a label, leave that value unknown.
        fully_above_edge = [text for node, text in labels if bounds(node)[3] < bounds(card)[3]]
        cards.append({
            'title': title,
            'category': category,
            'booking_conditions': list(dict.fromkeys(text for _, text in labels
                                                     if text in BOOKING or text == '立即确认')),
            'badges': list(dict.fromkeys(text for _, text in labels
                                        if text in TOUR_BADGES or re.fullmatch(r'\d+份起订', text))),
            'display_price': unique_value(text for text in fully_above_edge
                                          if re.fullmatch(r'[¥￥]\d+(?:\.\d{1,2})?\s*起', text)),
            'sold_label': unique_value(text for text in fully_above_edge
                                       if re.fullmatch(r'(?:月销|已售)\s*\d+(?:\.\d+)?[万千]?\+?', text)),
        })
    return cards


def modern_booking_fields(nodes, parents, title_node, window):
    header = parents[title_node]
    header_labels = {}
    for resource, field in (('c_spotdetail_openstatus_view', 'opening_texts'),
                            ('c_spotdetail_price_view', 'admission_texts')):
        sections = [node for node in header.iter('node')
                    if node.get('resource-id') == resource and inside_detail(node, header)]
        header_labels[field] = [text for _, text in bounded_labels(sections[0])] if len(sections) == 1 else []
    surrounding = parents.get(header)
    siblings = list(surrounding) if surrounding is not None else []
    notices = [node for node in siblings if node.get('resource-id') == 'c_spotdetail_notice_view'
               and inside_detail(node, surrounding) and inside_detail(node, window)]
    notice_display = None
    if len(notices) == 1:
        notice = notices[0]
        notice_display = unique_value(
            label for group in notice if inside_detail(group, notice)
            for node in group if node.get('class') == 'android.widget.TextView' and inside_detail(node, group)
            and re.match(r'公告[：:]\s*\S', label := node.get('text', '').strip())
        )
    filters = []
    for marker in nodes:
        if marker.get('resource-id') != 'tkt_sightdetail_quick_fl_view_sight_detail':
            continue
        row = parents.get(marker)
        if inside_detail(row, window) and inside_detail(marker, row):
            filters.extend(text for node, text in bounded_labels(row) if bounds(node) == bounds(marker))
    return {
        'layout': 'booking_review_nearby',
        **header_labels,
        'notice_display': notice_display,
        'price_texts': [text for text in header_labels['admission_texts'] if re.match(r'^门票[¥￥]\d', text)],
        'booking_filters': list(dict.fromkeys(filters)),
        'shelf_tour_cards': modern_tour_cards(nodes, window),
    }


def sight_detail_without_reviews(xml, expected_name):
    if not isinstance(expected_name, str) or not (name := expected_name.strip()):
        return None
    root = ET.fromstring(xml)
    nodes = [node for node in root.iter('node') if node.get('package') == APP]
    parents = {child: parent for parent in root.iter() for child in parent}
    titles = [node for node in nodes if node.get('resource-id') == 'gs_spotdetail_view_name']
    if len(titles) > 1 or any('条点评' in (node.get('text') or '') for node in nodes):
        return None
    if titles:
        title = titles[0]
        names = [(child.get('text') or '').strip() for child in title
                 if (child.get('text') or '').strip() and visible_detail_node(child)]
        if names != [name]:
            return None
    else:
        labels = [node for node in nodes if node.get('class') == 'android.widget.TextView'
                  and visible_detail_node(node) and (node.get('text') or '').strip() == name]
        if len(labels) != 1:
            return None
        title = parents.get(labels[0])
        if not visible_detail_node(title) or not any(
                child.get('resource-id') == 'c_spotdetail_view_hot' and visible_detail_node(child)
                for child in title):
            return None
    header = parents.get(title)
    if not visible_detail_node(title) or not visible_detail_node(header):
        return None
    # In the archived headers the rating row immediately follows the title group.
    siblings = list(header)
    following = siblings[siblings.index(title) + 1:]
    if not following or not visible_detail_node(following[0]):
        return None
    rating_group = following[0]
    marker = '暂无评分'
    for row in (rating_group, *rating_group):
        if row.get('class') != 'android.view.ViewGroup' or not visible_detail_node(row):
            continue
        labels = [(child.get('text') or '').strip() for child in row
                  if child.get('class') == 'android.widget.TextView' and visible_detail_node(child)]
        if labels.count(marker) == labels.count('写点评') == 1:
            return {'status': 'no_reviews', 'name': name, 'marker': marker}
    return None


def parse_sight_snapshot(xml, expected_name):
    # /* ===== 步骤1：核对页面；数据源：携程UI树；操作：1) 限定应用 2) 验证名称和详情标签 ===== */
    logger.info('开始核对景点详情')
    # 1.1 不读取其他应用节点；名称为操作者提供，不推断业务ID。
    root = ET.fromstring(xml)
    nodes = [n for n in root.iter('node') if n.get('package') == APP]
    parents = {child: parent for parent in root.iter() for child in parent}
    texts = [n.get('text', '').strip() for n in nodes if n.get('text', '').strip()]
    titles = [node for node in nodes if node.get('resource-id') == 'gs_spotdetail_view_name']
    title_node = titles[0] if len(titles) == 1 else None
    names = [node.get('text', '').strip() for node in title_node
             if node.get('package') == APP and node.get('text', '').strip()] if title_node is not None else []
    valid_name = names == [expected_name] if titles else expected_name in texts
    window = root.find('node')
    modern = has_modern_detail_tabs(nodes, parents, title_node, window)
    if modern:
        valid_name = [text for node, text in bounded_labels(title_node) if node in title_node] == [expected_name]
    if not expected_name or not valid_name or (not modern and not {'点评/笔记', '须知', '预订'}.issubset(texts)):
        raise ValueError('景点名称或详情页标识不匹配')
    logger.info('景点详情核对完成')
    # /* ===== 步骤2：提取展示字段；数据源：当前一屏；操作：1) 保留相对日期原文 2) 明示入口未展开 ===== */
    logger.info('开始提取景点展示字段')
    # 2.1 区分景区概览价和同一卡片明确展示的票品价。
    result = {'name': expected_name, 'source_channel': 'android_ui_snapshot',
              'identity_verification': 'operator_name_exact_match',
              'raw_hash': hashlib.sha256(xml.encode('utf-8')).hexdigest(),
              'opening_texts': [t for t in texts if '闭园' in t or ('开放' in t and re.search(r'\d{1,2}:\d{2}', t))],
              'price_texts': [t for t in texts if re.match(r'^门票[¥￥]\d', t)],
              'ticket_categories': list(dict.fromkeys(n.get('text', '').strip() for n in nodes if n.get('resource-id', '').startswith('左侧分类-') and n.get('text', '').strip())),
              'booking_conditions_visible': [t for t in texts if t in BOOKING],
              'policy_status': 'entry_visible_content_not_captured' if '优待政策' in texts else 'not_visible',
              'complete': False,
              'limitations': ['仅当前屏幕；不代表所有票种、日期或库存。', '明日等相对日期依赖原始采集时间，不自动换算。']}
    if title_node is not None:
        result.update(sight_header(nodes, parents, title_node))
    result['ticket_cards'] = ticket_cards(nodes, parents, modern=modern)
    if modern:
        result.update(modern_booking_fields(nodes, parents, title_node, window))
    logger.info('景点展示字段提取完成')
    return result


def capture_sight_snapshot(device, output, expected_name):
    # /* ===== 步骤1：采集当前详情；数据源：已连接设备；操作：1) 前后核验前台 2) 原子保存 ===== */
    logger.info('开始采集当前景点详情')
    # 1.1 时间记录在读取前，不用历史文件时间冒充实时采集。
    device.ensure_foreground()
    captured_at = datetime.now(timezone(timedelta(hours=8))).isoformat()
    xml = device.snapshot()
    device.ensure_foreground()
    result = parse_sight_snapshot(xml, expected_name)
    result['captured_at'] = captured_at
    # 1.2 每次独立文件，不覆盖其他来源，不保存完整屏幕或其他应用内容。
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    path = output / ('sight-detail-' + uuid.uuid4().hex + '.json')
    result['file'] = str(path.resolve())
    temporary = path.with_suffix('.part')
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)
    logger.info('当前景点详情保存完成')
    return result


if __name__ == '__main__':
    # /* ===== 步骤1：启动实时入口；数据源：命令行；操作：1) 连接唯一设备 2) 自动释放 ===== */
    import argparse
    from runner import Adb
    logging.basicConfig(level=logging.INFO)
    logger.info('开始景点实时采集入口')
    # 1.1 独立入口只执行当前屏采集，不触发预订或支付。
    parser = argparse.ArgumentParser(description='采集携程App当前景点详情屏')
    parser.add_argument('--adb', required=True)
    parser.add_argument('--name', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with Adb(args.adb, ui_backend='uiautomator2') as device:
        device.connect()
        print(json.dumps(capture_sight_snapshot(device, args.output, args.name), ensure_ascii=True, indent=2))
    logger.info('景点实时采集入口结束')
