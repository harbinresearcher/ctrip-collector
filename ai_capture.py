import hashlib
import json
import logging
import re
import uuid
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from subprocess import TimeoutExpired
from threading import Event

from core import bounds
from mobile_review_context import exact_count, read_review_context

logger = logging.getLogger(__name__)
APP_PACKAGE = 'ctrip.android.view'
DISPLAY_COUNT = re.compile(r'(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)')
RATING_DIMENSIONS = ('卫生', '环境', '服务', '设施')
SUMMARY_MANUAL_PROMPTS = {'安全验证', '请完成验证', '拖动滑块完成拼图', '请先登录'}


def rating_dimensions(title_node, parents):
    logger.info('开始配对酒店点评评分维度')
    header = parents.get(title_node)
    if header is None or header.get('package') != APP_PACKAGE:
        return []
    title_top = bounds(title_node)[1]
    labels, scores = {}, []
    for node in header:
        if node.get('package') != APP_PACKAGE or node.get('class') != 'android.widget.TextView':
            continue
        left, top, right, bottom = bounds(node)
        if not (left < right and top < bottom <= title_top):
            continue
        raw = node.get('text', '').strip()
        text = ''.join(raw.split())
        if text in RATING_DIMENSIONS:
            labels.setdefault(text, []).append((left, top, right, bottom))
        elif re.fullmatch(r'(?:[0-4]\.[0-9]|5\.0)', raw):
            scores.append((raw, left, top, right, bottom))
    ratings = []
    for dimension in RATING_DIMENSIONS:
        if len(labels.get(dimension, [])) != 1:
            continue
        left, top, right, bottom = labels[dimension][0]
        # Score and label must share a column and be directly above one another.
        matches = [value for value, x1, y1, x2, y2 in scores
                   if left < (x1 + x2) / 2 < right and x1 < (left + right) / 2 < x2
                   and 0 <= top - y2 <= bottom - top and y2 - y1 <= 2 * (bottom - top)]
        if len(matches) == 1:
            ratings.append({'label': dimension, 'score_text': matches[0]})
    logger.info('酒店点评评分维度配对完成：%s 项', len(ratings))
    return ratings


def save_ai_summary(path, result):
    # /* ===== 步骤1：保存总结；数据源：本次采集结果；操作：1) 写临时文件 2) 完整后替换 ===== */
    logger.info('开始保存 AI 总结')
    # 1.1 临时文件与目标同目录，失败时保留已保存的上一份。
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    logger.info('AI 总结保存完成')


def unique_summary_topics(sections):
    occurrences = Counter(row['topic'] for row in sections)
    return {row['topic']: row for row in sections if occurrences[row['topic']] == 1}


def matching_summary_topics(before, after):
    previous = unique_summary_topics(before['sections'])
    current = unique_summary_topics(after['sections'])
    return [(row, current[topic]) for topic, row in previous.items()
            if topic in current and row['body'] == current[topic]['body']]


def count_observation(parsed, digest):
    stage = ('expanded' if parsed['expanded_boundary_visible'] else
             'preview' if parsed['expand_entry_visible'] else 'visible')
    return {'stage': stage, 'sha256': digest,
            'topics': [{'topic': row['topic'], 'display_count': row['linked_count']}
                       for row in parsed['sections'] if row['linked_count'] is not None],
            'review_filters': parsed['review_filter_labels']}


def compare_display_counts(parsed, digest, *, preview=None):
    observations, changes = [], []
    if preview is not None:
        previous, preview_digest = preview
        observations.append(count_observation(previous, preview_digest))
        for before, after in matching_summary_topics(previous, parsed):
            old, new = exact_count(before['linked_count']), exact_count(after['linked_count'])
            if old is not None and new is not None and old != new:
                changes.append({'topic': before['topic'], 'preview_display_count': before['linked_count'],
                                'expanded_display_count': after['linked_count']})
    observations.append(count_observation(parsed, digest))
    return {'display_count_observations': observations, 'topic_count_changes': changes}


def persist_app_ai_summary(xml, result, place, resource_id, output, *, review_run_id=None, preview_xml=None):
    captured_at = datetime.now(timezone.utc)
    result.update(kind='hotel', name=place, resource_id=int(resource_id),
                  identity_source='operator_declared_current_phone_object',
                  captured_at=captured_at.isoformat())
    if review_run_id is not None:
        result['review_run_id'] = review_run_id
    folder = Path(output) / 'ai'
    folder.mkdir(parents=True, exist_ok=True)
    stamp = captured_at.strftime('%Y%m%dT%H%M%S%fZ')
    stem = folder / f'hotel-{resource_id}-{stamp}'
    payload = xml.encode('utf-8')
    evidence = stem.with_suffix('.xml')
    preview_file = stem.with_suffix('.preview.xml')
    preview = None
    created = []
    try:
        with evidence.open('xb') as stream:
            created.append(evidence)
            stream.write(payload)
        if preview_xml is not None:
            preview_payload = preview_xml.encode('utf-8')
            preview_digest = hashlib.sha256(preview_payload).hexdigest()
            previous = parse_ai(preview_xml)
            with preview_file.open('xb') as stream:
                created.append(preview_file)
                stream.write(preview_payload)
            result['preview_evidence_sha256'] = preview_digest
            preview = (previous, preview_digest)
        digest = hashlib.sha256(payload).hexdigest()
        result.update(evidence=str(evidence), evidence_sha256=digest)
        result.update(compare_display_counts(result, digest, preview=preview))
        save_ai_summary(stem.with_suffix('.json'), result)
    except BaseException:
        for file in created:
            file.unlink(missing_ok=True)
        raise
    return stem


def parse_ai(xml):
    return inspect_ai(xml)[0]


def inspect_ai(xml, *, choose_collapse=False):
    # /* ===== 步骤1：提取 AI 总结；数据源：当前 XML；操作：1) 确认 AI 标识 2) 按总结边界取段落 ===== */
    logger.info('开始解析 AI 总结')
    # 1.1 多窗口 XML 可能包含其他应用，只读取携程节点。
    root = ET.fromstring(xml)
    nodes = [node for node in root.iter('node') if node.get('package') == APP_PACKAGE
             and node.get('visible-to-user') != 'false' and node.get('text', '').strip()]
    texts = [node.get('text', '').strip() for node in nodes]
    parents = {child: parent for parent in root.iter() for child in parent}
    if not SUMMARY_MANUAL_PROMPTS.isdisjoint(texts):
        raise ValueError('酒店点评需要手动登录或验证。')
    titles = [(index, node) for index, node in enumerate(nodes) if texts[index] == '点评总结']
    markers = [(index, node) for index, node in enumerate(nodes) if texts[index] == '由AI生成']
    pairs = [(title_index, marker_index) for title_index, title in titles for marker_index, marker in markers
             if title_index < marker_index and parents[title] is parents[marker]]
    if len(pairs) != 1:
        raise ValueError('当前页面没有可识别的 AI 点评总结，请回到酒店全部评论顶部。')
    title_index, marker_index = pairs[0]
    title_node = nodes[title_index]
    card = parents[title_node]
    window = card
    while window in parents and parents[window] is not root:
        window = parents[window]
    card_nodes = set(card.iter('node'))
    start = marker_index + 1
    sections, lead = [], []
    boundary = False
    expand_control = collapse_control = None
    for node, text in zip(nodes[start:], texts[start:]):
        if node not in card_nodes:
            break
        if text == '收起':
            boundary = True
            collapse_control = node
            break
        if text == '查看全部总结':
            expand_control = node
            break
        if 'AI优选住客晒图' in text or text == '全部':
            break
        if '有帮助' in text or '没帮助' in text:
            continue
        # The observed Android layout exposes one paragraph and its count in the same container.
        if DISPLAY_COUNT.fullmatch(text):
            continue
        clean = text.replace('\ufffc', '')
        if match := re.fullmatch(r'([^:：\n]{1,40})[:：]\s*(.+)', clean, re.S):
            group = parents.get(node)
            linked_count = None
            if group is not None and group.get('package') == APP_PACKAGE:
                siblings = [child for child in group if child.get('package') == APP_PACKAGE
                            and child.get('text', '').strip()]
                if (len(siblings) == 2 and siblings[0] is node and siblings[1].get('visible-to-user') != 'false'
                        and DISPLAY_COUNT.fullmatch(count := siblings[1].get('text', '').strip())):
                    linked_count = count
            sections.append({'text': clean, 'topic': match[1].strip(), 'body': match[2].strip(),
                             'linked_count': linked_count})
        else:
            lead.append(text)
    image_count = None
    window_nodes = set(window.iter('node'))
    window_texts = [word for node, word in zip(nodes, texts) if node in window_nodes]
    header_texts = [word for node, word in zip(nodes[:title_index], texts[:title_index]) if node in window_nodes]
    if 'AI优选住客晒图' in window_texts:
        following = window_texts[window_texts.index('AI优选住客晒图') + 1:]
        if following and re.fullmatch(r'共\d+张', following[0]):
            image_count = int(re.search(r'\d+', following[0]).group())
    result = {'source': 'ctrip_android_ui', 'generated_by_ai': True, 'lead': lead,
              'header_texts': header_texts,
              'ai_selected_images': {'display_count': image_count, 'count_scope': 'entry_total_unverified',
                                     'selected_count': None, 'items': [], 'status': 'not_captured'},
              'sections': sections, 'expanded_boundary_visible': boundary,
              'rating_dimensions': rating_dimensions(title_node, parents),
              'expand_entry_visible': expand_control is not None,
              'review_filter_labels': read_review_context(window, 'hotel')['visible_filters'],
              'linked_review_scope': 'display_counts_only',
              'complete': False,
              'status': 'expanded_visible' if boundary and sections else 'partial'}
    logger.info('AI 总结解析完成：%s 段', len(sections))
    coordinates = None
    control = collapse_control if choose_collapse else expand_control
    if control is not None and control.get('enabled') != 'false':
        left, top, right, bottom = bounds(control)
        x1, y1, x2, y2 = bounds(card)
        screen_left, screen_top, screen_right, screen_bottom = bounds(window)
        if (max(x1, screen_left) <= left < right <= min(x2, screen_right)
                and max(y1, screen_top) <= top < bottom <= min(y2, screen_bottom)):
            coordinates = str((left + right) // 2), str((top + bottom) // 2)
    return result, coordinates


def parse_gallery(xml):
    # /* ===== 步骤1：解析图集分类；数据源：当前XML；操作：1) 验证图集标识 2) 区分计数与图片 ===== */
    logger.info('开始解析图集分类')
    # 1.1 仅从携程节点提取分类，避免覆盖层伪造图集标签。
    texts = [n.get('text', '').strip() for n in ET.fromstring(xml).iter('node')
             if n.get('package') == 'ctrip.android.view']
    # 1.1 只接收已验证的住客晒图页，数量不是图片文件。
    if '住客晒图' not in texts or '官方相册' not in texts:
        raise ValueError('尚未识别到住客图集')
    categories = {}
    for text in texts:
        match = re.fullmatch(r'(.+?)\s+(\d+)', text)
        if match:
            categories[match[1]] = int(match[2])
    if 'AI优选' not in categories:
        raise ValueError('图集尚未显示AI优选分类')
    result = {'selected_count': categories['AI优选'], 'visible_category_counts': categories,
              'category_scope': 'visible_tabs_only', 'metadata_status': 'captured',
              'items': [], 'status': 'not_captured'}
    logger.info('图集分类解析完成：AI优选%s张', result['selected_count'])
    return result


def capture_gallery_metadata(adb, xml, stem, stop):
    # /* ===== 步骤2：采集图集元数据；数据源：总结入口；操作：1) 有界读取 2) 保存证据并返回 ===== */
    logger.info('开始采集图集元数据')
    result = {'metadata_status': 'entry_not_visible'}
    entry = next((n for n in ET.fromstring(xml).iter('node')
                  if n.get('package') == 'ctrip.android.view'
                  and n.get('text', '').strip() == 'AI优选住客晒图'), None)
    opened = False
    try:
        # 2.1 不猜入口坐标，取消时不进入图集。
        if stop.is_set():
            result['metadata_status'] = 'cancelled'
        elif entry is not None:
            left, top, right, bottom = bounds(entry)
            adb.ensure_foreground()
            if stop.is_set():
                result['metadata_status'] = 'cancelled'
                return result
            adb.run('shell', 'input', 'tap', str((left + right) // 2), str((top + bottom) // 2))
            result['metadata_status'] = 'timeout'
            for _ in range(6):
                if stop.wait(0.5):
                    result['metadata_status'] = 'cancelled'
                    break
                adb.ensure_foreground()
                gallery_xml = adb.snapshot()
                try:
                    parsed = parse_gallery(gallery_xml)
                except ValueError:
                    continue
                # 2.2 只有确认图集后才返回，避免对未跳转页面误按返回。
                opened = True
                evidence = stem.with_suffix('.gallery.xml')
                evidence.write_text(gallery_xml, encoding='utf-8')
                result.update(parsed, evidence=str(evidence))
                break
    except Exception as exc:
        result.update(metadata_status='error', error=str(exc))
        logger.exception('图集元数据采集失败，保留总结')
    finally:
        if opened:
            try:
                adb.ensure_foreground()
                adb.run('shell', 'input', 'keyevent', 'KEYCODE_BACK')
                result['return_action'] = 'back_sent'
            except Exception as exc:
                result['return_error'] = str(exc)
        logger.info('图集元数据采集结束')
    return result


def observe_expansion(adb, stop, previous):
    for _ in range(6):
        if stop.wait(0.5):
            return None, 'cancelled'
        try:
            adb.ensure_foreground()
            xml = adb.snapshot()
            adb.ensure_foreground()
            parsed = parse_ai(xml)
        except (ET.ParseError, ValueError):
            return None, 'context_changed'
        except (OSError, RuntimeError, TimeoutExpired):
            return None, 'device_unavailable'
        if stop.is_set():
            return None, 'cancelled'
        if not matching_summary_topics(previous, parsed):
            return None, 'context_changed'
        if parsed['expanded_boundary_visible']:
            return (xml, parsed), 'expanded'
        if not parsed['expand_entry_visible'] and len(parsed['sections']) > len(previous['sections']):
            return (xml, parsed), 'expanded_partial'
    return None, 'timeout'


def capture_ai(adb, kind, place, resource_id, output, stop=None, include_gallery=True):
    """Keep the proven preview and associate only a verified expansion with it."""
    logger.info('开始保存 AI 证据')
    if kind != 'hotel' or not str(resource_id).isdigit() or not place.strip():
        raise ValueError('AI 自动展开当前仅验证酒店；请填写名称与数字对象 ID。')
    stop = stop or Event()
    if stop.is_set():
        return {'status': 'cancelled', 'sections': []}
    adb.ensure_foreground()
    xml = adb.snapshot()
    result, target = inspect_ai(xml)
    preview_xml = None
    expansion_status = 'already_expanded' if result['expanded_boundary_visible'] else 'entry_not_visible'
    if target is not None and not stop.is_set():
        adb.ensure_foreground()
        if not stop.is_set():
            adb.run('shell', 'input', 'tap', *target)
            expanded, expansion_status = observe_expansion(adb, stop, result)
            if expanded is not None:
                preview_xml = xml
                xml, result = expanded
    if stop.is_set():
        expansion_status = 'cancelled'
        result['status'] = 'cancelled'
    result['expansion_status'] = expansion_status
    gallery_safe = expansion_status not in ('context_changed', 'device_unavailable')
    if include_gallery and not gallery_safe:
        result['ai_selected_images']['metadata_status'] = 'summary_context_changed'
    stem = persist_app_ai_summary(xml, result, place, resource_id, output, preview_xml=preview_xml)
    if include_gallery and gallery_safe:
        result['ai_selected_images'].update(capture_gallery_metadata(adb, xml, stem, stop))
        if stop.is_set():
            result['status'] = 'cancelled'
    save_ai_summary(stem.with_suffix('.json'), result)
    logger.info('AI 证据保存完成')
    return result
