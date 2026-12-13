"""携程 Android 8.96.4 实测页面解析；保留原始证据，不承诺全量。"""
import csv
import hashlib
import json
import logging
import re
import sqlite3
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from mobile_review_fields import SHOPPING_SCORE, extract_card_fields, sight_accessibility_counts

logger = logging.getLogger(__name__)
REVIEW_DATE = r'\d{4}-\d{2}-\d{2}'
DATE_PATTERNS = {'hotel': r'\d{4}年\d{1,2}月入住', 'sight': REVIEW_DATE, 'restaurant': REVIEW_DATE}
APP = 'ctrip.android.view'


def bounds(node):
    values = [int(x) for x in re.findall(r'-?\d+', node.get('bounds', ''))]
    return values if len(values) == 4 else [0, 0, 0, 0]


def visible_hotel_review_tiles(card, body):
    app = 'ctrip.android.view'
    left, _, right, bottom = bounds(body)
    card_left, _, card_right, card_bottom = bounds(card)
    width = right - left
    if width <= 0:
        return None

    def app_branch(node):
        if node.get('package') == app:
            yield node
            for child in node:
                yield from app_branch(child)

    candidates = []
    tolerance = max(2, width // 100)
    for grid in card:
        if grid.get('class') != 'android.view.ViewGroup' or grid.get('package') != app:
            continue
        gx, gy, gr, gb = bounds(grid)
        if abs(gx - left) > tolerance or abs(gr - right) > tolerance or not bottom <= gy < gb <= card_bottom:
            continue
        tiles = set()
        for cell in app_branch(grid):
            box = bounds(cell)
            x, y, r, b = box
            # The hotel grid has two coincident image layers per tile, unlike badges or avatars.
            if not (card_left <= gx <= x < r <= gr <= card_right and gy <= y < b <= gb):
                continue
            tile_width, tile_height = r - x, b - y
            tile_fraction = tile_width / width
            # Historical layouts showed square tiles in three columns, and 4:3 tiles in two.
            expected_ratio = (1 if .29 <= tile_fraction <= .35 else
                              .75 if .45 <= tile_fraction <= .52 else None)
            if expected_ratio is None or abs(tile_height - expected_ratio * tile_width) > max(2, tile_width * .015):
                continue
            if sum(child.get('package') == app and child.get('class') == 'android.widget.ImageView'
                   and bounds(child) == box for child in cell) == 2:
                tiles.add(tuple(box))
        if tiles:
            candidates.append(sorted(tiles, key=lambda box: (box[1], box[0])))
    return candidates[0] if len(candidates) == 1 else None


def visible_sight_review_tiles(card, body, parents):
    scroll = parents.get(parents.get(card))
    if (parents.get(body) is not card or scroll is None or scroll.get('package') != APP
            or scroll.get('class') != 'android.widget.ScrollView' or scroll.get('scrollable') != 'true'
            or not review_ancestry_available(card, parents)):
        return []
    left, top, right, bottom = bounds(scroll)
    text_left, _, text_right, text_end = bounds(body)
    text_width = text_right - text_left
    card_left, card_top, card_right, card_bottom = bounds(card)
    if text_width <= 0:
        return []
    tiles = set()
    children = list(card)
    for tile in children[children.index(body) + 1:]:
        if (tile.get('package') != APP or tile.get('class') != 'android.view.ViewGroup' or len(tile) != 2
                or tile.get('visible-to-user') == 'false'
                or any(node.get('package') != APP or node.get('class') != 'android.widget.ImageView'
                       or node.get('visible-to-user') == 'false' or node.get('content-desc')
                       or node.get('resource-id') for node in tile)):
            continue
        box = bounds(tile)
        x, y, r, b = box
        if (bounds(tile[0]) != box
                or not max(left, text_left, card_left) <= x < r <= min(right, text_right, card_right)
                or not max(top, card_top, text_end) <= y < b < min(bottom, card_bottom)):
            continue
        width, height = r - x, b - y
        fraction = width / text_width
        wide = .69 <= fraction <= .73
        square = (wide or .25 <= fraction <= .30) and abs(height - width) <= max(2, width * .02)
        portrait = (wide or .39 <= fraction <= .44) and abs(height - width * 4 / 3) <= max(2, width * .02)
        if not (square or portrait):
            continue
        # The archived mosaic has a second, centered image layer inside the media preview.
        ix, iy, ir, ib = bounds(tile[1])
        if (x <= ix < ir <= r and y <= iy < ib <= b and .37 * width <= ir - ix <= .43 * width
                and abs((ir - ix) - (ib - iy)) <= 2
                and abs(ix + ir - x - r) <= 3 and abs(iy + ib - y - b) <= 3):
            tiles.add(tuple(box))
    return sorted(tiles)


def restaurant_photo_badge(nodes, tile):
    background, label = nodes
    if (background.get('package') != APP or background.get('class') != 'android.view.ViewGroup'
            or label.get('package') != APP or label.get('class') != 'android.widget.TextView'
            or len(background) or len(label) or background.get('text', '').strip()
            or any(node.get(attribute, '').strip() for node in nodes
                   for attribute in ('content-desc', 'resource-id'))):
        return None
    match = re.fullmatch(r'([1-9][0-9]{0,8})图', label.get('text', ''))
    if not match:
        return None
    x, y, r, b = bounds(background)
    tx, ty, tr, tb = tile
    lx, ly, lr, lb = bounds(label)
    # The confirmed counter covers the lower-right corner of the final image.
    if (tx <= x <= lx < lr <= r == tr and ty <= y <= ly < lb <= b == tb
            and r - x <= .4 * (tr - tx) and b - y <= .25 * (tb - ty) and int(match[1]) > 3):
        return int(match[1])
    return None


def inline_review_body_control(card, body, parents):
    scroll = parents.get(parents.get(card))
    if (parents.get(body) is not card or body.get('class') != 'android.widget.TextView'
            or scroll is None or scroll.get('package') != APP or scroll.get('class') != 'android.widget.ScrollView'
            or scroll.get('scrollable') != 'true'):
        return None
    # A blank shade and its action label occupy the last line of the same review body.
    index = list(card).index(body)
    overlay = card[index + 1:index + 3]
    if len(overlay) != 2 or any(node.get('package') != APP or len(node) for node in overlay):
        return None
    shade, label = overlay
    action = label.get('text')
    if (shade.get('class') != 'android.view.View'
            or any(shade.get(key) for key in ('text', 'resource-id', 'content-desc'))
            or label.get('class') != 'android.widget.TextView' or action not in ('全文', '收起')
            or not review_ancestry_available(label, parents)):
        return None
    left, top, right, bottom = bounds(body)
    sx, sy, sr, sb = bounds(shade)
    x, y, r, b = bounds(label)
    vx, vy, vr, vb = bounds(scroll)
    if ((left + right) // 2 <= sx <= x < r <= sr <= right
            and (top + bottom) // 2 <= sy <= y < b <= bottom and b <= sb <= bottom + 2
            and vx <= x < r <= vr and vy <= y < b <= vb):
        return action, [x, y, r, b]
    return None


def visible_restaurant_review_tiles(card, body, parents):
    column = parents.get(card)
    scroll = parents.get(column)
    if (column is None or column.get('package') != APP or scroll is None or scroll.get('package') != APP
            or scroll.get('class') != 'android.widget.ScrollView' or scroll.get('scrollable') != 'true'):
        return None, None, False

    left, top, right, bottom = bounds(scroll)
    _, card_top, _, card_bottom = bounds(card)
    text_left, _, text_right, text_bottom = bounds(body)
    text_width = text_right - text_left
    rows = []
    unrecognized = False
    for group in card:
        if group.get('package') != APP or group.get('class') != 'android.view.ViewGroup':
            continue
        x, y, r, b = bounds(group)
        if (not (left <= x < r <= right and max(top, card_top, text_bottom) <= y < b <= min(bottom, card_bottom))
                or abs(x - text_left) > 2 or abs(r - text_right) > 2):
            continue
        if len(group) not in (2, 3, 5):
            # 2.4 位置像图片行但子节点数不在已验证范围（如两列 + 图片数徽标共 4 个）：
            #     记为未适配，不能表现成「这条点评没有图片」。
            unrecognized = True
            continue
        columns = 2 if len(group) == 2 else 3
        minimum, maximum = (.44, .52) if columns == 2 else (.28, .35)
        tiles = []
        for cell in group[:columns]:
            box = bounds(cell)
            photo = cell
            if cell.get('class') == 'android.view.ViewGroup' and len(cell) == 1:
                photo = cell[0]
            tl, tt, tr, tb = box
            width = tr - tl
            if (cell.get('package') != APP or photo.get('package') != APP
                    or photo.get('class') != 'android.widget.ImageView'
                    or photo.get('resource-id') != 'image' or photo.get('content-desc') != 'image'
                    or bounds(photo) != box or x > tl or tr > r or [tt, tb] != [y, b]
                    or not minimum * text_width <= width <= maximum * text_width or abs(width - (tb - tt)) > 2):
                break
            tiles.append(tuple(box))
        if len(tiles) != columns:
            continue
        tiles.sort()
        if (tiles[0][0] != x or tiles[-1][2] != r or any(
                not 0 < next_tile[0] - tile[2] <= .08 * text_width for tile, next_tile in zip(tiles, tiles[1:]))):
            continue
        displayed = None
        if len(group) == 5:
            displayed = restaurant_photo_badge(group[columns:], tiles[-1])
            if displayed is None:
                continue
            # The badge itself obscures part of the final preview; crop only the unobstructed two.
            tiles.pop()
        rows.append((tiles, displayed))
    if len(rows) == 1:
        return rows[0][0], rows[0][1], False
    return None, None, unrecognized


def review_ancestry_available(node, parents):
    while node is not None:
        if node.get('visible-to-user') == 'false' or node.get('enabled') == 'false':
            return False
        node = parents.get(node)
    return True


def shopping_review_rows(root, *, locate_expansion=False, locate_media=False):
    rows = []
    locate = locate_expansion or locate_media
    parents = {child: parent for parent in root.iter() for child in parent} if locate else {}
    for scroll in root.iter('node'):
        if (scroll.get('package') != APP or scroll.get('class') != 'android.widget.ScrollView'
                or len(scroll) != 1 or scroll[0].get('package') != APP):
            continue
        viewport = bounds(scroll)
        left, _, right, _ = viewport
        nodes = [node for node in scroll[0] if node.get('package') == APP]
        # The app exposes each card's background and its content as siblings.
        markers = [index for index, node in enumerate(nodes) if node.get('class') == 'android.view.ViewGroup'
                   and len(node) == 0 and not (node.get('text') or node.get('content-desc'))
                   and bounds(node)[::2] == [left, right]]
        can_locate = locate and review_ancestry_available(scroll[0], parents)
        for start, end in zip(markers, markers[1:] + [len(nodes)]):
            if row := shopping_review_row(nodes[start:end], viewport, locate_expansion=locate_expansion and can_locate,
                                          locate_media=locate_media and can_locate):
                rows.append(row)
    return rows


def shopping_full_text_control(group, body, card_bottom):
    if group.get('visible-to-user') == 'false' or group.get('enabled') == 'false':
        return None
    body_left, _, body_right, body_bottom = bounds(body)
    group_bottom = min(bounds(group)[3], card_bottom)
    controls = []
    children = list(group)
    for control in children[children.index(body) + 1:]:
        if (control.get('package') != APP or control.get('class') != 'android.view.ViewGroup'
                or control.get('clickable') != 'true' or control.get('enabled') != 'true'
                or control.get('visible-to-user') != 'true' or len(control) != 1):
            continue
        left, top, right, bottom = bounds(control)
        label = control[0]
        x1, y1, x2, y2 = bounds(label)
        if (left == body_left and top == body_bottom and left <= x1 < x2 <= right <= body_right
                and top <= y1 < y2 <= bottom <= group_bottom
                and label.get('package') == APP and label.get('class') == 'android.widget.TextView'
                and label.get('text') in {'全文', '收起'} and label.get('visible-to-user') == 'true'
                and label.get('enabled') == 'true'):
            controls.append((label.get('text'), (left, top, right, bottom)))
    return controls[0] if len(controls) == 1 else None


def shopping_media_tile_bounds(nodes, viewport, card, body, date):
    left, top, right, bottom = viewport
    media_top = max(top, card[1], bounds(body)[3])
    media_bottom = min(bottom, card[3], bounds(date)[1])

    def visible(node, class_name):
        return (node.get('package') == APP and node.get('class') == class_name
                and node.get('visible-to-user') == 'true' and node.get('enabled') == 'true')

    # The review's carousel is a sibling of its body and date. Ignore adjacent cards' carousels.
    carousels = [node for node in nodes if visible(node, 'android.widget.HorizontalScrollView')
                 and node.get('scrollable') == 'true' and len(node) == 1
                 and (box := bounds(node))[::2] == [left, right]
                 and media_top <= box[1] < box[3] <= media_bottom]
    if len(carousels) != 1 or not visible(carousels[0][0], 'android.view.ViewGroup'):
        return []
    carousel = carousels[0]
    _, carousel_top, _, carousel_bottom = bounds(carousel)
    tiles = set()
    for cell in carousel[0]:
        if (not visible(cell, 'android.view.ViewGroup') or cell.get('clickable') != 'true'
                or len(cell) != 1 or not visible(cell[0], 'android.widget.ImageView')):
            continue
        cx, cy, cr, cb = bounds(cell)
        x, y, r, b = bounds(cell[0])
        width = r - x
        # Only complete square images count. The narrow next tile is often partly visible at an edge.
        if (left <= cx <= x < r <= cr <= right and carousel_top <= cy <= y < b <= cb <= carousel_bottom
                and .28 * (right - left) <= width <= .35 * (right - left)
                and abs(width - (b - y)) <= max(2, width * .015)):
            tiles.add((x, y, r, b))
    return sorted(tiles)


def shopping_review_row(nodes, viewport, *, locate_expansion=False, locate_media=False):
    bounds_region = bounds(nodes[0])
    _, top, _, bottom = bounds_region
    width = viewport[2] - viewport[0]
    if width <= 0 or top >= bottom:
        return None
    entries = [(index, node, node.get('text', '').strip()) for index, node in enumerate(nodes)
               if node.get('class') == 'android.widget.TextView'
               and top <= bounds(node)[1] < bounds(node)[3] <= bottom]
    scores = [(index, score) for index, _, label in entries if (score := SHOPPING_SCORE.fullmatch(label))]
    dates = [(index, label) for index, _, label in entries if re.fullmatch(REVIEW_DATE, label)]
    if len(scores) != 1 or len(dates) != 1:
        return None
    (rating_index, score), (date_index, date) = scores[0], dates[0]
    avatars = [i for i in range(1, rating_index - 1)
               if nodes[i].get('class') == 'android.view.ViewGroup'
               and len(nodes[i]) == 1 and nodes[i][0].get('package') == APP
               and nodes[i][0].get('class') == 'android.widget.ImageView'
               and nodes[i + 1].get('class') == 'android.widget.TextView'
               and bounds(nodes[i])[2] <= bounds(nodes[i + 1])[0]]
    if len(avatars) != 1:
        return None
    body_nodes = [(group, node) for group in nodes[rating_index + 1:date_index]
                  if group.get('class') == 'android.view.ViewGroup'
                  for node in group if node.get('package') == APP and node.get('class') == 'android.widget.TextView'
                  and node.get('text', '').strip()
                  and (box := bounds(node))[2] - box[0] >= width * .7
                  and top <= box[1] < box[3] <= bottom]
    if len(body_nodes) != 1:
        return None
    group, body = body_nodes[0]
    content = body.get('text')
    rating = f'{float(score[1]):.1f}'
    texts = [branch.get('text') for node in nodes[1:] for branch in node.iter('node')
             if branch.get('package') == APP and branch.get('text', '').strip()]
    control = shopping_full_text_control(group, body, min(bottom, viewport[3]))
    has_expand = ((control is not None and control[0] == '全文')
                  or any(word.strip() in ('展开', '展开全文') for word in texts))
    fields = extract_card_fields('shopping', texts, content, rating)
    tiles = shopping_media_tile_bounds(nodes[nodes.index(group) + 1:date_index], viewport,
                                       bounds_region, body, nodes[date_index])
    if tiles:
        fields['media_tiles_visible'] = len(tiles)
    row = {'author': nodes[avatars[0] + 1].get('text', '').strip(), 'date': date, 'date_kind': 'review_date',
           'rating': rating, 'content': content, 'has_expand': has_expand,
           'raw_texts': texts, 'card_fields': fields}
    if locate_media and tiles:
        row['media_tile_bounds'] = tiles
    if locate_expansion and control and viewport[1] <= control[1][1]:
        row['body_control'] = control
    return row


def restaurant_leaf_visible(node, card, parents):
    left, top, right, bottom = bounds(card)
    x1, y1, x2, y2 = bounds(node)
    if not (left <= x1 < x2 <= right and top <= y1 < y2 <= bottom):
        return False
    while node is not card:
        if node.get('visible-to-user') == 'false':
            return False
        node = parents[node]
    return card.get('visible-to-user') != 'false'


def hotel_body_control(card, body, parents):
    # Reply and review controls have identical captions but separate containers.
    container = parents.get(body)
    if container is None or container is card or container.get('package') != APP:
        return None
    if not review_ancestry_available(body, parents):
        return None
    left, top, right, bottom = bounds(container)
    controls = []
    for node in container.iter('node'):
        if node is body or node.get('package') != APP or node.get('visible-to-user') == 'false':
            continue
        text = node.get('text', '').strip()
        if text in ('展开', '收起'):
            x, y, r, b = bounds(node)
            if not review_ancestry_available(node, parents) or not (left <= x < r <= right and top <= y < b <= bottom):
                return None
            controls.append((text, [x, y, r, b]))
        elif text and not re.fullmatch(r'[\ue000-\uf8ff]', text):
            return None
    return controls[0] if len(controls) == 1 else None


def hotel_review_tail(root, previous, current):
    """仅关联上屏最后一张卡与本屏滚动列表首张缺头卡。"""
    if not previous:
        return None
    row = previous[-1]
    body = row['content']
    if (len(body.strip()) < 32 or row['has_expand']
            or sum(item['content'] == body for item in previous + current) != 1):
        return None
    nodes = list(root.iter('node'))
    matches = [n for n in nodes if n.get('text') == body]
    if len(matches) != 1:
        return None
    parents = {child: parent for parent in root.iter() for child in parent}
    card = matches[0]
    while card in parents:
        group = parents[card]
        scroll = parents.get(group)
        if scroll is not None and scroll.get('class') == 'android.widget.ScrollView':
            if group[0] is not card or scroll[0] is not group:
                return None
            break
        card = group
    else:
        return None
    leaves = [n for n in card.iter('node') if n.get('text', '').strip()]
    if any(n.get('package') != 'ctrip.android.view' or not review_ancestry_available(n, parents)
           for n in leaves):
        return None
    texts = [n.get('text') for n in leaves]
    if texts[0] != body or any(re.fullmatch(DATE_PATTERNS['hotel'], t) for t in texts):
        return None
    fields = extract_card_fields('hotel', texts, body, row['rating'])
    if not fields.get('hotel_reply'):
        return None
    return {**row, 'raw_texts': texts, 'card_fields': fields}


def parse_reviews(xml, kind, *, locate_expansion=False, locate_media=False, locate_date=False):
    # /* ================================================================
    # 步骤1：定位完整评论卡片
    # 数据源：本次 XML；操作：1) 验证所属应用 2) 按日期和评分定位最近祖先
    # ================================================================ */
    logger.info('开始解析 %s 页面', kind)
    # 1.1 拒绝错误输入，不将错误页当作空评论页。
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError('页面 XML 损坏') from exc
    if not any(n.get('package') == 'ctrip.android.view' for n in root.iter('node')):
        raise ValueError('当前界面不是携程')
    if kind == 'shopping':
        rows = shopping_review_rows(root, locate_expansion=locate_expansion, locate_media=locate_media)
        logger.info('购物页面解析完成，识别 %s 张评论卡片', len(rows))
        return rows
    parents = {child: parent for parent in root.iter() for child in parent}
    pattern = re.compile(DATE_PATTERNS[kind])
    rows = []
    # 1.2 从日期向上找包含单个日期、评分及正文的最小容器。
    for date_node in root.iter('node'):
        if (date_node.get('package') != 'ctrip.android.view' or date_node not in parents
                or not pattern.fullmatch(date_node.get('text', ''))):
            continue
        header = list(parents[date_node])
        # 1.2.1 多窗口 XML 中的其他应用节点不参与作者或正文匹配。
        author_nodes = [n for n in header[:header.index(date_node)]
                        if n.get('package') == 'ctrip.android.view' and n.get('text', '').strip()]
        if not author_nodes:
            continue
        author = author_nodes[0].get('text')
        card = date_node
        while card in parents:
            card = parents[card]
            if card.get('package') != 'ctrip.android.view':
                break
            leaves = [n for n in card.iter('node') if n.get('package') == 'ctrip.android.view'
                      and n.get('text', '').strip()]
            if sum(bool(pattern.fullmatch(n.get('text', ''))) for n in leaves) != 1:
                break
            rating_node = next((n for n in leaves if re.fullmatch(r'[0-5]\.\d', n.get('text', ''))), None)
            if rating_node is None:
                continue
            width = bounds(card)[2] - bounds(card)[0]
            body_nodes = [n for n in leaves[leaves.index(rating_node) + 1:]
                          if n.get('text', '').strip()
                          and bounds(n)[2] - bounds(n)[0] >= width * .65
                          and not n.get('text', '').startswith(('酒店回复', '商家回复'))]
            if not body_nodes:
                continue
            # 1.3 保留完整节点文本，不按字数过滤；日期类型单独标记。
            texts = [n.get('text', '') for n in leaves
                     if kind != 'restaurant' or restaurant_leaf_visible(n, card, parents)]
            # 1.4 实测卡片正文位于首个宽文本节点，其后可能是平台宣传文案。
            body = body_nodes[0].get('text', '')
            rating = rating_node.get('text')
            fields = extract_card_fields(kind, texts, body, rating)
            if kind == 'sight':
                heading_and_body = texts[leaves.index(rating_node):leaves.index(body_nodes[0]) + 1]
                for field, value in sight_accessibility_counts(card.get('content-desc'), heading_and_body).items():
                    # A numbered control in the visible card takes precedence over the accessibility description.
                    fields.setdefault(field, value)
            tiles = visible_hotel_review_tiles(card, body_nodes[0]) if kind == 'hotel' else None
            if kind == 'sight':
                tiles = visible_sight_review_tiles(card, body_nodes[0], parents)
            if kind == 'restaurant':
                tiles, photo_count, unrecognized = visible_restaurant_review_tiles(card, body_nodes[0], parents)
                if photo_count is not None:
                    fields['photo_count_display'] = photo_count
                if unrecognized:
                    fields['media_layout_unrecognized'] = 1
            if tiles:
                fields['media_tiles_visible'] = len(tiles)
            body_control = (inline_review_body_control(card, body_nodes[0], parents)
                            if kind in ('sight', 'restaurant') else None)
            full_text_entry = body_control is not None and body_control[0] == '全文'
            if full_text_entry:
                fields['full_text_entry_observed'] = True
            if kind == 'hotel':
                body_control = hotel_body_control(card, body_nodes[0], parents)
                has_expand = body_control is not None and body_control[0] == '展开'
            else:
                # 只认正文容器里的控件：整卡文本里出现的「展开」常常属于被截断的
                # 商家回复，按它标记正文折叠会把非长评算成待补采（见 issue #23）。
                has_expand = body_control is not None and body_control[0] in ('展开', '全文')
            rows.append({'author': author, 'date': date_node.get('text'),
                         'date_kind': 'stay_month' if kind == 'hotel' else 'review_date',
                         'rating': rating, 'content': body,
                         'has_expand': has_expand, 'raw_texts': texts,
                         'card_fields': fields})
            if locate_date:
                rows[-1]['review_date_bounds'] = bounds(date_node)
            if locate_media and tiles:
                rows[-1]['media_tile_bounds'] = tiles
            if locate_expansion and body_control is not None:
                rows[-1]['body_control'] = body_control
            break
    logger.info('页面解析完成，识别 %s 张评论卡片', len(rows))
    return rows


class Store:
    def __init__(self, folder):
        # /* ============================================================
        # 步骤2：准备持久存储
        # 目标：本地 SQLite；操作：1) 创建目录 2) 建立唯一记录键
        # ============================================================ */
        logger.info('开始打开数据库')
        # 2.1 所有写入限制在选定输出目录。
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.folder / 'reviews.sqlite3')
        self.db.execute('''CREATE TABLE IF NOT EXISTS reviews (
            key TEXT PRIMARY KEY, kind TEXT, place TEXT, author TEXT, date TEXT,
            date_kind TEXT, rating TEXT, content TEXT, has_expand INTEGER,
            raw_texts TEXT, source TEXT, captured_at TEXT)''')
        self.db.commit()
        logger.info('数据库打开完成')

    def save(self, kind, place, rows, source):
        # /* ============================================================
        # 步骤3：保存去重后的评论
        # 数据源：解析结果；操作：1) 计算内容指纹 2) 事务写入证据路径
        # ============================================================ */
        logger.info('开始保存评论')
        before = self.db.total_changes
        # 3.1 同一正文不同作者或对象保留；指纹不是服务端评论 ID。
        for row in rows:
            fingerprint = json.dumps([kind, place, row['author'], row['date'], row['content']], ensure_ascii=False)
            key = hashlib.sha256(fingerprint.encode('utf-8')).hexdigest()
            self.db.execute('INSERT OR IGNORE INTO reviews VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                            (key, kind, place, row['author'], row['date'], row['date_kind'],
                             row['rating'], row['content'], int(row['has_expand']),
                             json.dumps(row['raw_texts'], ensure_ascii=False), source,
                             datetime.now(timezone.utc).isoformat()))
        self.db.commit()
        added = self.db.total_changes - before
        logger.info('保存完成，新增 %s 条', added)
        return added

    def count(self, kind, place):
        return self.db.execute('SELECT count(*) FROM reviews WHERE kind=? AND place=?', (kind, place)).fetchone()[0]

    def export(self, kind, place):
        # /* ============================================================
        # 步骤4：导出可核对的 CSV
        # 数据源：数据库；操作：1) 精确筛选对象 2) 转义公式并原子替换
        # ============================================================ */
        logger.info('开始导出 CSV')
        # 4.1 文件名使用摘要，不将用户输入拼入文件路径。
        tag = hashlib.sha256((kind + ':' + place).encode()).hexdigest()[:12]
        target = self.folder / f'{kind}-{tag}.csv'
        temporary = target.with_suffix('.csv.tmp')
        cursor = self.db.execute('SELECT * FROM reviews WHERE kind=? AND place=? ORDER BY rowid', (kind, place))
        with temporary.open('w', encoding='utf-8-sig', newline='') as output:
            writer = csv.writer(output)
            writer.writerow([item[0] for item in cursor.description])
            for row in cursor:
                writer.writerow(["'" + value if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')) else value for value in row])
        temporary.replace(target)
        logger.info('CSV 导出完成：%s', target)
        return target

    def close(self):
        self.db.close()
