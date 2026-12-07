"""Read the currently displayed media catalog on an App sight page."""

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from core import bounds
from sight_gallery_thumbnails import capture_thumbnails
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


def album_image(card, scroll, image_id):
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
                images.append(node)
    return images[0] if len(images) == 1 else None


def album_tile(card, scroll, image_id):
    image = album_image(card, scroll, image_id)
    return tuple(bounds(image)) if image is not None else None


def exclude_overlay(crop, overlay):
    left, top, right, bottom = crop
    x1, y1, x2, y2 = overlay
    if x1 >= x2 or y1 >= y2 or max(left, x1) >= min(right, x2) or max(top, y1) >= min(bottom, y2):
        return crop
    bands = ((left, top, min(right, x1 - 8), bottom), (max(left, x2 + 8), top, right, bottom),
             (left, top, right, min(bottom, y1 - 8)), (left, max(top, y2 + 8), right, bottom))
    clear = [box for box in bands if box[2] - box[0] >= 64 and box[3] - box[1] >= 64]
    return max(clear, key=lambda box: (box[2] - box[0]) * (box[3] - box[1]), default=None)


def crop_photo_regions(root, scroll, photos):
    parents = {child: parent for parent in root.iter() for child in parent}
    regions = {}
    scroll_box = tuple(bounds(scroll))
    for tile, image in photos.items():
        crop = tile
        branch = image
        while crop and branch in parents:
            parent = parents[branch]
            if parent.get('visible-to-user') == 'false':
                crop = None
                break
            siblings = list(parent)
            for other in siblings[siblings.index(branch) + 1:]:
                if other.get('visible-to-user') == 'false':
                    continue
                box = tuple(bounds(other))
                # The empty touch target in the image layer is not an image overlay.
                if (branch is image and other.get('class') == GROUP and other.get('clickable') == 'true'
                        and len(other) == 0 and not text(other) and box == tile):
                    continue
                crop = exclude_overlay(crop, box)
                if not crop:
                    break
            branch = parent
        if crop and min(crop[2] - crop[0], crop[3] - crop[1]) >= 64:
            partial = crop != tile or any(a == b for a, b in zip(tile, scroll_box))
            regions[crop] = (tile, partial)
    return regions


def inspect_sight_native_media(xml, expected_name, *, locate_crops=False):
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
    photos = {}
    for card in cards:
        if bounds(card)[1] >= bottom:
            image = album_image(card, scroll, 'image')
            if image is not None:
                photos[tuple(bounds(image))] = image
    previews = {box for card in cards if bounds(card)[3] <= top and (box := album_tile(card, scroll, ''))}
    result = {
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
    regions = crop_photo_regions(root, scroll, photos) if locate_crops else {}
    return result, regions, bounds(window)


def parse_sight_native_media(xml, expected_name):
    result, _, _ = inspect_sight_native_media(xml, expected_name)
    return result


def write_photo_crops(path, result, regions, pictures):
    manifest = {'source_method': 'android_sight_native_media_display_crops',
                'name': result['name'], 'captured_at': result['captured_at'], 'raw_hash': result['raw_hash'],
                'report_file': Path(result['file']).name, 'run_id': result['run_id'],
                'identity_verification': result['identity_verification'], 'original_files': False,
                'complete': False, 'photos': []}
    with ZipFile(path, 'x') as archive:
        for index, (crop, _, data) in enumerate(pictures, 1):
            tile, partial = regions[crop]
            member = f'photos/{index:02d}.png'
            archive.writestr(member, data)
            manifest['photos'].append({'file': member, 'crop_bounds': list(crop), 'tile_bounds': list(tile),
                                       'partial_tile': partial, 'sha256': hashlib.sha256(data).hexdigest()})
        archive.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))


def capture_sight_native_media(device, output, name, stop, *, save_crops=False):
    if stop.is_set():
        return {'reason': 'cancelled', 'complete': False}
    device.ensure_foreground()
    captured_at = datetime.now(timezone(timedelta(hours=8))).isoformat()
    xml = device.snapshot()
    device.ensure_foreground()
    if stop.is_set():
        return {'reason': 'cancelled', 'complete': False}
    result, regions, viewport = inspect_sight_native_media(xml, name, locate_crops=save_crops)
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex
    path = output / f'sight-native-media-{run_id}.json'
    result.update(captured_at=captured_at, file=str(path), run_id=run_id)
    stage = path.with_suffix('.json.part')
    archive = path.with_suffix('.zip')
    archive_stage = archive.with_suffix('.zip.part')
    pictures = []
    if save_crops:
        status, pictures = capture_thumbnails(device, xml, [(region, None) for region in sorted(regions)],
                                              viewport, stop)
        if stop.is_set() or status == 'cancelled':
            return {'reason': 'cancelled', 'complete': False}
        result['photo_crops'] = {'status': status, 'saved_count': len(pictures)}
        if pictures:
            result['photo_crops']['archive'] = archive.name
            result['limitations'].append('裁图只保存目录上可核对的显示区域，可能只包含照片格的一部分。')
    archive_published = False
    try:
        if pictures:
            write_photo_crops(archive_stage, result, regions, pictures)
        stage.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        if pictures:
            archive_stage.replace(archive)
            archive_published = True
        stage.replace(path)
    except OSError:
        if archive_published:
            archive.unlink(missing_ok=True)
        raise
    finally:
        stage.unlink(missing_ok=True)
        archive_stage.unlink(missing_ok=True)
    return result
