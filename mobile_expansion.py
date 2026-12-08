"""Verify visible App review cards and capture their expanded text."""
import logging
import re
import xml.etree.ElementTree as ET

from core import bounds, parse_reviews, review_ancestry_available

logger = logging.getLogger(__name__)
EXPANSION_LABELS = {'hotel': '展开', 'sight': '全文', 'restaurant': '全文', 'shopping': '全文'}


def checked_expansion_counts(expansion):
    keys = ('attempted', 'accepted', 'unverified')
    if (not isinstance(expansion, dict)
            or any(type(expansion.get(key)) is not int or expansion[key] < 0 for key in keys)
            or expansion['accepted'] + expansion['unverified'] > expansion['attempted']):
        return None
    result = {key: expansion[key] for key in keys}
    if type(expansion.get('reused')) is int and expansion['reused'] > 0:
        result['reused'] = expansion['reused']
    return result


def visible_expansion_cards(rows, root, kind):
    screen_node = next((node for node in root.iter('node') if node.get('package') == 'ctrip.android.view'), None)
    if screen_node is None:
        return
    screen = bounds(screen_node)
    for row in rows:
        control = row.get('body_control')
        if not control or control[0] != EXPANSION_LABELS[kind]:
            continue
        left, top, right, bottom = control[1]
        if screen[0] <= left < right <= screen[2] and screen[1] <= top < bottom <= screen[3]:
            yield row


def card_identity(row):
    return tuple(row[key] for key in ('author', 'date', 'rating', 'date_kind'))


def verified_review_xml(xml, root, place, scope_reader, title_reader):
    texts = {node.get('text', '') for node in root.iter('node') if node.get('package') == 'ctrip.android.view'}
    if not texts & {'安全验证', '请完成验证', '拖动滑块完成拼图', '请先登录'}:
        if scope_reader is not None:
            title, scroll, _ = scope_reader(root)
            if title == place and scroll is not None:
                parents = {child: parent for parent in root.iter() for child in parent}
                if review_ancestry_available(scroll, parents):
                    return ET.tostring(scroll, encoding='unicode')
        elif (title_reader is None or title_reader(root) == place) and (
                '全部' in texts and texts & {'好评', '差评', '有图·视频'}):
            return xml
    raise ValueError('展开时已离开目标点评页，停止采集')


def expand_card(adb, target, stop, *, kind='hotel', place=None, scope_reader=None, title_reader=None):
    logger.info('开始核对待展开的%s点评', kind)
    adb.ensure_foreground()
    before = adb.snapshot()
    root = ET.fromstring(before)
    before_review = verified_review_xml(before, root, place, scope_reader, title_reader)
    matches = [row for row in parse_reviews(before_review, kind, locate_expansion=True)
               if card_identity(row) == card_identity(target) and row['content'] == target['content']]
    current = next(visible_expansion_cards(matches, root, kind), None) if len(matches) == 1 else None
    if current is None:
        return 'unverified', None, None, ()
    # Coordinates are taken from the fresh snapshot, not reused after scrolling.
    left, top, right, bottom = current['body_control'][1]
    if stop.is_set():
        raise InterruptedError('已停止评论展开')
    adb.ensure_foreground()
    adb.run('shell', 'input', 'tap', str((left + right) // 2), str((top + bottom) // 2))
    if stop.wait(0.8) or stop.is_set():
        raise InterruptedError('已停止评论展开')
    adb.ensure_foreground()
    after = adb.snapshot()
    after_root = ET.fromstring(after)
    after_review = verified_review_xml(after, after_root, place, scope_reader, title_reader)
    rows = parse_reviews(after_review, kind, locate_expansion=True)
    if stop.is_set():
        raise InterruptedError('已停止评论展开')
    candidates = [row for row in rows if card_identity(row) == card_identity(target)]
    if len(candidates) != 1:
        return 'unverified', after, None, ()
    row = candidates[0]
    if row.get('body_control', ('',))[0] != '收起':
        return 'unverified', after, None, ()
    prefix = re.sub(r'(?:…+|\.{3,})$', '', target['content'].rstrip())
    unchanged = kind == 'shopping' and row['content'] == target['content']
    longer = len(prefix) >= 20 and len(row['content']) > len(target['content']) and row['content'].startswith(prefix)
    if not (unchanged or longer):
        return 'unverified', after, None, ()
    logger.info('已核对同一点评展开后的正文')
    return 'accepted', after, row, visible_expansion_cards(rows, after_root, kind)
