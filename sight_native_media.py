"""Read the currently displayed media catalog on an App sight page."""

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from core import bounds
from sight_guide import app_nodes, text
from sight_review_navigation import MANUAL_PROMPTS, visible_in
from sight_snapshot import APP


MEDIA_TAB = '图片/视频'
SIGHT_TABS = (MEDIA_TAB, '景点详情', '必看指南', '用户点评')
PHOTO_FILTER = 'gs_sightphotoalbum_view_photofilter'
ALBUM_CARD = 'c_despoi_album_view'
TEXT = 'android.widget.TextView'
VIEW = 'android.view.View'
GROUP = 'android.view.ViewGroup'
IMAGE = 'android.widget.ImageView'


def tab_underlines(tab):
    labels = [node for node in tab if node.get('class') == TEXT and visible_in(node, tab, read_only=True)
              and text(node) == tab.get('content-desc')]
    if len(labels) != 1:
        return
    label = bounds(labels[0])
    for group in tab:
        if group.get('class') != GROUP or not visible_in(group, tab, read_only=True):
            continue
        left, top, right, bottom = bounds(group)
        if (label[0] <= left < right <= label[2] and label[3] <= top
                and bottom - top < label[3] - label[1]
                and len(group) == 1 and group[0].get('class') == VIEW
                and bounds(group[0]) == bounds(group) and visible_in(group[0], group, read_only=True)):
            yield group


def find_media_panel(window, expected_name):
    navigations = []
    for parent in app_nodes(window):
        tabs = [node for node in parent if node.get('content-desc') in SIGHT_TABS
                and node.get('class') == GROUP and visible_in(node, parent, read_only=True)]
        if tuple(node.get('content-desc') for node in tabs) == SIGHT_TABS:
            navigations.append((parent, tabs))
    if len(navigations) != 1:
        raise ValueError('无法确认景点的图片/视频导航')
    parent, tabs = navigations[0]
    first, last = tabs[0], tabs[-1]
    toolbar = [node for branch in list(parent)[:list(parent).index(first)] for node in app_nodes(branch)
               if node.get('class') == TEXT and any(char.isalnum() for char in text(node))
               and visible_in(node, branch, read_only=True) and bounds(node)[3] <= bounds(first)[1]]
    if not expected_name or [text(node) for node in toolbar] != [expected_name]:
        raise ValueError('景点媒体页标题与所填名称不匹配')
    underlined = [tab for tab in tabs for _ in tab_underlines(tab)]
    selected = [tab for tab in tabs if tab.get('selected') == 'true' or tab.get('checked') == 'true']
    if underlined != [first] or (selected and selected != [first]):
        raise ValueError('请打开该景点的图片/视频标签')

    panels = [(body, node) for body in list(parent)[list(parent).index(last) + 1:]
              if bounds(body)[1] >= bounds(last)[3] and visible_in(body, parent, read_only=True)
              for node in body if node.get('class') == 'android.widget.ScrollView'
              and node.get('scrollable') == 'true' and visible_in(node, body, read_only=True)]
    if len(panels) != 1:
        raise ValueError('无法确认景点的图片/视频区域')
    return panels[0]


def category_labels(panel, scroll):
    strips = [node for node in list(panel)[:list(panel).index(scroll)]
              if visible_in(node, panel, read_only=True) and bounds(node)[3] <= bounds(scroll)[1]]
    if len(strips) != 1:
        raise ValueError('无法确认景点的媒体分类')
    strip = strips[0]
    labels = [text(label) for control in strip if control.get('clickable') == 'true'
              and visible_in(control, strip, read_only=True) for label in control
              if label.get('class') == TEXT and visible_in(label, control, read_only=True)
              and text(label) and text(label) == control.get('content-desc')]
    if {'视频', '官方图片'}.isdisjoint(labels):
        raise ValueError('无法确认景点的媒体分类')
    return list(dict.fromkeys(labels))


def photo_filters(scroll):
    rails = []
    for rail in app_nodes(scroll):
        if (rail.get('class') != 'android.widget.HorizontalScrollView'
                or not visible_in(rail, scroll, read_only=True)):
            continue
        labels = [text(label) for control in app_nodes(rail)
                  if control.get('resource-id') == PHOTO_FILTER and visible_in(control, rail, read_only=True)
                  for label in control if label.get('class') == TEXT and text(label)
                  and visible_in(label, control, read_only=True)]
        if labels.count('全部') == 1:
            rails.append((rail, list(dict.fromkeys(labels))))
    if len(rails) != 1:
        raise ValueError('无法核对景点照片筛选栏')
    return rails[0]


def album_tile(card, scroll, image_id):
    images = []
    for layer in card:
        if not visible_in(layer, card, read_only=True):
            continue
        for node in layer:
            if (node.get('class') != IMAGE or node.get('resource-id', '') != image_id
                    or not visible_in(node, layer, read_only=True)
                    or not visible_in(node, scroll, read_only=True)
                    or bounds(node) != bounds(layer)):
                continue
            controls = [control for control in layer if control.get('class') == GROUP
                        and control.get('clickable') == 'true' and bounds(control) == bounds(node)
                        and visible_in(control, layer, read_only=True)]
            if len(controls) == 1:
                images.append(tuple(bounds(node)))
    return images[0] if len(images) == 1 else None


def parse_sight_native_media(xml, expected_name):
    root = ET.fromstring(xml)
    windows = [node for node in root if node.get('package') == APP
               and node.get('visible-to-user') != 'false' and any(bounds(node))]
    if len(windows) != 1:
        raise ValueError('无法确认携程媒体窗口')
    window = windows[0]
    if any(text(node) in MANUAL_PROMPTS for node in app_nodes(window)):
        raise ValueError('携程要求登录或验证，请在处理后重新打开采集页面。')
    panel, scroll = find_media_panel(window, expected_name)
    categories = category_labels(panel, scroll)
    rail, filters = photo_filters(scroll)
    top, bottom = bounds(rail)[1::2]
    cards = [node for node in app_nodes(scroll) if node.get('resource-id') == ALBUM_CARD
             and visible_in(node, scroll, read_only=True)]
    photos = {box for card in cards if bounds(card)[1] >= bottom and (box := album_tile(card, scroll, 'image'))}
    previews = {box for card in cards if bounds(card)[3] <= top and (box := album_tile(card, scroll, ''))}
    return {
        'name': expected_name,
        'source_method': 'android_sight_native_media_snapshot',
        'identity_verification': 'operator_name_exact_match',
        'complete': False,
        'raw_hash': hashlib.sha256(xml.encode('utf-8')).hexdigest(),
        'primary_category_labels': categories,
        'photo_filter_labels': filters,
        'visible_photo_tile_count': len(photos),
        'visible_upper_preview_count': len(previews),
        'limitations': ['只统计 App 图片/视频页本屏可辨认的条目，未取得媒体总数。',
                        '上部预览类型未核验。未打开条目或下载媒体文件。'],
    }


def capture_sight_native_media(device, output, name, stop):
    if stop.is_set():
        return {'reason': 'cancelled', 'complete': False}
    device.ensure_foreground()
    captured_at = datetime.now(timezone(timedelta(hours=8))).isoformat()
    xml = device.snapshot()
    device.ensure_foreground()
    if stop.is_set():
        return {'reason': 'cancelled', 'complete': False}
    result = parse_sight_native_media(xml, name)
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    path = output / ('sight-native-media-' + uuid.uuid4().hex + '.json')
    result.update(captured_at=captured_at, file=str(path))
    stage = path.with_suffix('.json.part')
    try:
        stage.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        stage.replace(path)
    finally:
        stage.unlink(missing_ok=True)
    return result
