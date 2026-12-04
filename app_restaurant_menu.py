"""Read the dedicated restaurant recommendation page in Ctrip for Android."""
import re
from xml.etree import ElementTree as ET

from core import bounds
from sight_guide import text
from sight_snapshot import APP


WEB_VIEW = 'android.webkit.WebView'
VIEW = 'android.view.View'
TEXT_VIEW = 'android.widget.TextView'
MENU_TITLE = '推荐菜'
DISPLAY_COUNT = re.compile(r'\(([1-9][0-9]{0,4})\)')


def app_view(node, class_name):
    return node.tag == 'node' and node.get('package') == APP and node.get('class') == class_name


def visible_bounds(node):
    left, top, right, bottom = bounds(node)
    if node.get('visible-to-user') != 'false' and left < right and top < bottom:
        return left, top, right, bottom
    return None


def overlaps(node, area):
    box = visible_bounds(node)
    if box is None:
        return False
    left, top, right, bottom = area
    return left < box[2] and box[0] < right and top < box[3] and box[1] < bottom


def photo_description(card, column, title, area):
    # The observed photo layout puts the optional description as the sole sibling of its title.
    if len(column) != 2:
        return None
    node = column[1]
    if not app_view(node, TEXT_VIEW) or node.get('clickable') == 'true':
        return None
    box = visible_bounds(node)
    if not box or box[1] < bounds(title)[3]:
        return None
    for left, top, right, bottom in (area, bounds(card), bounds(column)):
        if not (left <= box[0] and top <= box[1] and box[2] <= right and box[3] <= bottom):
            return None
    description = text(node)
    return description if any(char.isalpha() for char in description) else None


def dish_details(card, area):
    if not app_view(card, VIEW) or len(card) < 2 or not overlaps(card, area):
        return None
    first, second = card[:2]
    if not app_view(first, VIEW) or not app_view(second, VIEW):
        return None
    first_box, second_box = visible_bounds(first), visible_bounds(second)
    if not first_box or not second_box:
        return None

    # Photo cards separate the photo from the title and description column.
    photo_layout = first_box[2] <= second_box[0] and len(second) and app_view(second[0], TEXT_VIEW)
    if photo_layout:
        title = second[0]
    # Text-only cards put their title in the first branch, above the row's two actions.
    elif (len(first) == 1 and app_view(first[0], TEXT_VIEW) and len(card) == 3
          and app_view(card[2], VIEW) and first_box[3] <= second_box[1]
          and any(app_view(node, TEXT_VIEW) and text(node) == '\ue956' for node in card[2])):
        title = first[0]
    else:
        return None
    if not overlaps(title, area) or not (name := text(title)) or not any(char.isalnum() for char in name):
        return None
    row = {'name': name}
    if photo_layout and (description := photo_description(card, second, title, area)):
        row['description_display'] = description
    return row


def parse_restaurant_menu_details(xml) -> tuple[int, list[dict], tuple[int, int, int, int] | None]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError('推荐菜页面读取失败') from exc

    pages = [node for node in root.iter('node') if app_view(node, WEB_VIEW)
             and text(node) == MENU_TITLE and visible_bounds(node)]
    if len(pages) != 1:
        raise ValueError('未核验到推荐菜专页')
    # H5 页面会在同一 WebView 下再挂一个 0 尺寸节点（真机为 [0,0][0,0]），
    # 只按可见的布局子节点定位，避免把额外节点当成布局变化。
    layouts = [child for child in pages[0] if app_view(child, VIEW) and visible_bounds(child)]
    if len(layouts) != 1:
        raise ValueError('未核验到推荐菜专页')
    layout = layouts[0]
    if len(layout) < 2:
        raise ValueError('推荐菜专页缺少列表')
    header, listing = layout[:2]
    header_box, list_box = visible_bounds(header), visible_bounds(listing)
    if not app_view(header, VIEW) or not app_view(listing, VIEW) or not header_box or not list_box:
        raise ValueError('推荐菜专页缺少表头或列表')
    labels = [text(node) for node in header if app_view(node, TEXT_VIEW) and overlaps(node, header_box)]
    if len(labels) != 2 or labels[0] != MENU_TITLE or not (match := DISPLAY_COUNT.fullmatch(labels[1])):
        raise ValueError('未核验到推荐菜展示总数')
    total = int(match[1])

    # The fixed header and floating add button overlap the list's reported bounds.
    left, top, right, bottom = list_box
    top = max(top, header_box[3])
    button_tops = [box[1] for section in layout[2:] if app_view(section, VIEW)
                   for button in section if app_view(button, VIEW) and (box := visible_bounds(button))
                   if any(app_view(label, TEXT_VIEW) and text(label) == '新增推荐菜'
                          and overlaps(label, box) for label in button)]
    bottom = min([bottom, *button_tops])
    if top >= bottom:
        raise ValueError('推荐菜列表不可见')
    area = (left, top, right, bottom)
    dishes = [dish for card in listing if (dish := dish_details(card, area))]
    if not dishes or len(dishes) > total:
        raise ValueError('未核验到可见推荐菜卡片')
    at_end = any(app_view(node, TEXT_VIEW) and text(node) == '没有更多了' and overlaps(node, area)
                 for node in listing)
    return total, dishes, area if listing.get('scrollable') == 'true' and not at_end else None


def parse_restaurant_menu(xml) -> tuple[int, list[str], tuple[int, int, int, int] | None]:
    total, dishes, area = parse_restaurant_menu_details(xml)
    return total, [dish['name'] for dish in dishes], area

