"""Read the current screen of Ctrip's App sight guide."""
import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from core import bounds
from sight_snapshot import APP, inside_detail, unique_value


SECTION = 'gs_sightmoredetail_view_'
PERIOD = re.compile(r'全年|[0-9]{1,2}月[0-9]{1,2}日.*[0-9]{1,2}月[0-9]{1,2}日')
HOURS = re.compile(r'\d{1,2}:\d{2}\s*[-–—~至]\s*\d{1,2}:\d{2}')
TEMPERATURE = re.compile(r'[-−]?\d{1,2}\s*/\s*[-−]?\d{1,2}\s*℃')


def app_nodes(branch):
    if branch.tag == 'node' and branch.get('package') == APP:
        yield branch
        for child in branch:
            yield from app_nodes(child)


def text(node):
    return node.get('text', '').strip()


def section_nodes(guide, parents, name):
    anchors = [node for node in app_nodes(guide) if node.get('resource-id') == SECTION + name]
    if len(anchors) != 1:
        return []
    anchor = anchors[0]
    siblings = list(parents[anchor])
    nodes = list(app_nodes(anchor))
    # Android exposes some section text as siblings of the empty section marker.
    for branch in siblings[siblings.index(anchor) + 1:]:
        if branch.get('resource-id', '').startswith(SECTION):
            break
        nodes.extend(app_nodes(branch))
    return nodes


def weather_before_opening(parents, navigation, anchor):
    if anchor is None or not any(
            text(node) == '天气' and inside_detail(node, branch)
            for branch in parents[navigation] if bounds(branch) == bounds(navigation)
            for node in app_nodes(branch)):
        return []
    content = parents[anchor]
    if parents.get(content) is None or parents[content].get('class') != 'android.widget.ScrollView':
        return []
    panels = []
    for branch in list(content)[:list(content).index(anchor)]:
        if not inside_detail(branch, content):
            continue
        rows = []
        for day, icon, amount in zip(branch, list(branch)[1:], list(branch)[2:]):
            if (text(day) in {'今天', '明天', '后天'} and icon.get('class') == 'android.widget.ImageView'
                    and TEMPERATURE.fullmatch(text(amount))
                    and all(inside_detail(node, branch) for node in (day, icon, amount))):
                rows.append({'day_label': text(day), 'temperature_text': text(amount)})
        if rows and len(rows) == len({row['day_label'] for row in rows}):
            panels.append(rows)
    return panels[0] if len(panels) == 1 else []


def opening_controls(opening, anchor):
    if anchor is None:
        return [], []
    options = [text(node) for node in opening if text(node) in {'列表', '日历'} and inside_detail(node, anchor)]
    feedback = []
    for marker, label in (('gs_spotdetail_view_timecorrect', '时间正确'),
                          ('gs_spotdetail_view_timeincorrect', '时间有误')):
        labels = [text(child) for node in opening if node.get('resource-id') == marker
                  and inside_detail(node, anchor) for child in node if inside_detail(child, node)
                  and re.fullmatch(rf'{label}(?:[（(]\d{{1,8}}人[）)])?', text(child))]
        if len(labels) == 1:
            count = re.search(r'\d+', labels[0])
            feedback.append({'label': label, 'displayed_count': int(count[0]) if count else None})
    return options if len(options) == 2 and len(set(options)) == 2 else [], feedback


def visible_descendants(container):
    for node in container:
        if inside_detail(node, container):
            yield node
            yield from visible_descendants(node)


def ticket_display(guide, parents, page):
    sections = [node for node in app_nodes(guide) if node.get('resource-id') == SECTION + 'ticket']
    words, booking_entry = [], None
    if len(sections) == 1:
        section = sections[0]
        content = parents[section]
        scroll = parents.get(content)
        if (scroll is not None and scroll.get('class') == 'android.widget.ScrollView'
                and inside_detail(scroll, guide) and inside_detail(content, scroll)
                and inside_detail(section, content)):
            # The App can expose text above the scroll viewport even when marked visible.
            words = list(dict.fromkeys(text(node) for node in visible_descendants(section) if text(node)))
            rows = [row for row in section if inside_detail(row, section) and any(
                text(node) == '门票信息' and inside_detail(node, row) for node in row)]
            if len(rows) == 1:
                entries = [text(node) for node in visible_descendants(rows[0]) if text(node) == '去购票']
                booking_entry = entries[0] if len(entries) == 1 else None

    footer_entries = [text(node) for band in page if inside_detail(band, page) and bounds(band)[1] >= bounds(guide)[3]
                      for button in band if button.get('resource-id') == SECTION + 'book'
                      and button.get('clickable') == 'true' and inside_detail(button, band)
                      for node in button if text(node) == '查看门票' and inside_detail(node, button)]
    return {
        'ticket_price_texts': [word for word in words if re.fullmatch(r'门票\s*[¥￥]\s*[0-9]+(?:\.[0-9]{1,2})?\s*起?', word)],
        'booking_notes': [word for word in words if word.startswith(('补充说明：', '补充说明:'))],
        'ticket_booking_entry_label': booking_entry,
        'ticket_footer_entry_label': footer_entries[0] if len(footer_entries) == 1 else None,
    }


def parse_sight_guide(xml, expected_name):
    root = ET.fromstring(xml)
    parents = {child: node for node in root.iter() for child in node}
    nodes = [node for window in root for node in app_nodes(window)]
    navigation = [node for node in nodes if node.get('resource-id') == 'gs_sightmoredetail_navlist']
    first_tabs = [node for node in nodes if node.get('content-desc') == '图片/视频'
                  and (parent := parents.get(node)) is not None and parent.get('package') == APP
                  and any(tab.get('content-desc') == '必看指南' and tab.get('package') == APP for tab in parent)]
    if len(navigation) != 1 or len(first_tabs) != 1:
        raise ValueError('未找到景点「必看指南」，请打开该标签后再试')
    first = first_tabs[0]
    tabs_parent = parents[first]
    if navigation[0] not in tabs_parent.iter():
        raise ValueError('无法确认「必看指南」属于当前景点页面')
    toolbar_branches = list(tabs_parent)[:list(tabs_parent).index(first)]
    toolbar = [word for branch in toolbar_branches for node in app_nodes(branch)
               if (word := text(node)) and any(char.isalnum() for char in word)]
    if not expected_name or toolbar != [expected_name]:
        raise ValueError('景点指南标题与所填名称不匹配')

    guide = parents[navigation[0]]
    opening = section_nodes(guide, parents, 'opentime')
    opening_anchor = opening[0] if opening else None
    weather = weather_before_opening(parents, navigation[0], opening_anchor)
    view_options, opening_feedback = opening_controls(opening, opening_anchor)
    tickets = ticket_display(guide, parents, tabs_parent)
    open_words = list(dict.fromkeys(text(node) for node in opening if text(node)))
    periods = []
    for container in opening:
        words = [text(node) for node in container if node.get('package') == APP and text(node)]
        if len(words) == 2 and PERIOD.fullmatch(words[0]) and HOURS.search(words[1]):
            item = {'period_text': words[0], 'hours_text': words[1]}
            if item not in periods:
                periods.append(item)
    paired_hours = {item['hours_text'] for item in periods}
    duration = unique_value(word for word in open_words if word.startswith('建议时长'))
    status = unique_value(word for word in open_words
                          if re.match(r'^(今日|今天|明日|明天).*(开放|闭园|关闭|休园)', word))
    other_hours = [word for word in open_words if word not in paired_hours and word != status and HOURS.search(word)]
    notes = [word for word in open_words if '公示' in word or '当地时间' in word]
    if not any((duration, status, periods, other_hours, notes, weather, *tickets.values())):
        raise ValueError('当前屏未读到开放时间或门票信息，请滚到「必看指南」上方再试')
    return {
        'name': expected_name, 'source_method': 'android_sight_guide_snapshot',
        'identity_verification': 'operator_name_exact_match', 'complete': False,
        'raw_hash': hashlib.sha256(xml.encode('utf-8')).hexdigest(),
        'visit_duration_text': duration, 'opening_status_text': status, 'opening_periods': periods,
        'other_opening_hours_texts': other_hours, 'opening_notes': notes,
        'weather_display': weather, 'opening_view_options': view_options, 'opening_feedback': opening_feedback,
        **tickets,
        'limitations': ['仅记录当前屏的 App 展示；未读预约库存和其他日期详情。',
                        '今日、明日等保留原文；票价与开放状态以采集时的页面展示为准。'],
    }


def capture_sight_guide(device, output, name):
    device.ensure_foreground()
    captured_at = datetime.now(timezone(timedelta(hours=8))).isoformat()
    xml = device.snapshot()
    device.ensure_foreground()
    result = parse_sight_guide(xml, name)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    path = output / ('sight-guide-' + uuid.uuid4().hex + '.json')
    result.update(captured_at=captured_at, file=str(path.resolve()))
    staged = path.with_suffix('.part')
    staged.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    staged.replace(path)
    return result
