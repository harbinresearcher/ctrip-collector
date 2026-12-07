"""Extract operator-selected text labels from public Android app pages."""
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from subprocess import TimeoutExpired
from xml.etree import ElementTree as ET

from app_hotel_list import swipe_results
from core import bounds
from mobile_scoped_store import MOBILE_REVIEW_RUN_ID
from runner import REVIEW_ACTION_REQUIRED
from sight_guide import app_nodes
from sight_snapshot import APP
from workbench_result_files import open_output_file


SOURCE = 'android_selected_page_fields'
SCREEN_FILE = re.compile(r'[0-9]{5,6}\.xml')
XML_LIMIT = 8 * 1024 * 1024
MAX_FIELD_SCREENS = 20
VERTICAL_SCROLLERS = {'android.widget.ScrollView', 'android.widget.ListView',
                      'androidx.core.widget.NestedScrollView'}


class UnmatchedTitle(ValueError):
    pass


class LivePageIssue(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def validate_labels(labels):
    if (not isinstance(labels, list) or not 1 <= len(labels) <= 30
            or any(not isinstance(label, str) or not 1 <= len(label.strip()) <= 60
                   or any(char in label for char in '\r\n：:') for label in labels)):
        raise ValueError('请逐行输入 1 至 30 个可见标签，标签本身无需冒号')
    cleaned = [label.strip() for label in labels]
    if len(set(cleaned)) != len(cleaned):
        raise ValueError('请删除重复的页面标签')
    return cleaned


def page_fields(xml, title, labels):
    return inspect_page_fields(xml, title, labels)[0]


def inspect_page_fields(xml, title, labels, *, live=False, scrolling=False):
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError('原始页面 XML 无法解析') from exc
    candidates = []
    app_windows = []
    for window in root:
        left, top, right, bottom = bounds(window)
        if window.get('package') == APP and left < right and top < bottom:
            app_windows.append(window)
        texts = {}
        for node in app_nodes(window):
            if (node.get('password') == 'true' or node.get('class') == 'android.widget.EditText'
                    or node.get('visible-to-user') == 'false'):
                continue
            value = node.get('text', '').replace('\ufffc', '').strip()
            x1, y1, x2, y2 = bounds(node)
            if (value and any(char.isalnum() for char in value)
                    and left <= x1 < x2 <= right and top <= y1 < y2 <= bottom):
                texts[node] = value
        if live and not REVIEW_ACTION_REQUIRED.isdisjoint(texts.values()):
            raise LivePageIssue('operator_action_required')
        exact_matches = [node for node, value in texts.items() if value == title]
        if exact_matches:
            candidates.append((texts, exact_matches, window))
    if live and len(app_windows) > 1:
        raise LivePageIssue('page_obscured')
    if len(candidates) != 1 or len(candidates[0][1]) != 1:
        raise UnmatchedTitle('找不到唯一的页面名称，请确认名称与当前公开页面完全一致')
    texts, (title_node,), window = candidates[0]
    title_box = bounds(title_node)
    anchor = (title_node.get('class'), title_node.get('resource-id'), title_box)
    parents = {child: parent for parent in root.iter() for child in parent if child in texts}
    fields = []
    for label in labels:
        pattern = re.compile(re.escape(label) + r'\s*[:：]\s*(\S.*)', re.S)
        values = []
        for node, word in texts.items():
            if match := pattern.fullmatch(word):
                values.append(match[1].strip())
            elif word.rstrip('：:').strip() == label and (parent := parents.get(node)) is not None:
                siblings = [child for child in parent.iter('node') if child in texts]
                # Only use a separate value when the immediate container has exactly two visible texts.
                if len(siblings) == 2 and siblings[0] is node:
                    value = texts[siblings[1]]
                    if value.rstrip('：:').strip() not in labels:
                        values.append(value)
        values = list(dict.fromkeys(values))
        fields.append({'label': label, 'values': values,
                       'status': 'not_found' if not values else 'matched' if len(values) == 1 else 'multiple'})
    result = {'raw_hash': hashlib.sha256(xml.encode('utf-8')).hexdigest(), 'fields': fields}
    return result, anchor, scroll_target(window, title_box) if scrolling else None


def scroll_target(window, title_box):
    left, _, right, bottom = bounds(window)
    candidates = []
    for node in app_nodes(window):
        if (node.get('class') not in VERTICAL_SCROLLERS or node.get('scrollable') != 'true'
                or node.get('visible-to-user') == 'false'):
            continue
        x1, y1, x2, y2 = bounds(node)
        if (left <= x1 < x2 <= right and title_box[3] <= y1 < y2 <= bottom
                and x2 - x1 >= 100 and y2 - y1 >= 350):
            candidates.append(node)
    return candidates[0] if len(candidates) == 1 else None


def read_live_frame(device, title, labels, stop, *, scrolling):
    device.ensure_foreground()
    observed_at = datetime.now(timezone.utc).isoformat()
    xml = device.snapshot()
    device.ensure_foreground()
    if stop.is_set():
        raise LivePageIssue('cancelled')
    if len(xml.encode('utf-8')) > XML_LIMIT:
        raise LivePageIssue('unreadable_screen')
    result, anchor, target = inspect_page_fields(xml, title, labels, live=True, scrolling=scrolling)
    return {'observed_at': observed_at, **result}, anchor, target


def capture_live_fields(device, title, labels, stop, screens, skipped, checkpoint, *, max_pages):
    scrolling = max_pages > 1
    seen = set()
    title_anchor = None
    for number in range(1, max_pages + 1):
        if stop.is_set():
            return 'cancelled'
        try:
            frame, anchor, target = read_live_frame(device, title, labels, stop, scrolling=scrolling)
            if frame['raw_hash'] in seen:
                if stop.wait(0.45):
                    return 'cancelled'
                frame, anchor, target = read_live_frame(device, title, labels, stop, scrolling=scrolling)
                if frame['raw_hash'] in seen:
                    raise LivePageIssue('no_movement')
            if title_anchor is not None and anchor != title_anchor:
                raise UnmatchedTitle('页面标题位置已变化')
        except UnmatchedTitle:
            if not scrolling:
                raise
            reason = 'title_mismatch'
        except LivePageIssue as exc:
            if exc.reason == 'cancelled':
                return exc.reason
            reason = exc.reason
        except ValueError:
            if not scrolling:
                raise
            reason = 'unreadable_screen'
        except (OSError, RuntimeError, TimeoutExpired):
            if not scrolling:
                raise
            reason = 'device_unavailable'
        else:
            title_anchor = anchor
            seen.add(frame['raw_hash'])
            screens.append({'screen': number, **frame})
            if number == max_pages:
                return 'screen_limit' if scrolling else 'read'
            if target is None:
                return 'no_scroll_target'
            checkpoint(number)
            try:
                if not swipe_results(device, target, stop) or stop.wait(0.65):
                    return 'cancelled'
            except (OSError, RuntimeError, TimeoutExpired):
                return 'device_unavailable'
            continue

        skipped.append({'screen': number, 'reason': reason})
        return reason
    return 'screen_limit'


def summarize_fields(labels, screens):
    observed = {label: {} for label in labels}
    for screen in screens:
        for field in screen['fields']:
            for value in field['values']:
                observed[field['label']].setdefault(value, []).append(screen['screen'])
    return [
        {'label': label, 'values': [{'value': value, 'screens': numbers} for value, numbers in values.items()],
         'status': 'not_found' if not values else 'matched' if len(values) == 1 else 'multiple'}
        for label, values in observed.items()
    ]


def raw_run_folder(output, run):
    root = Path(output).resolve() / 'raw'
    path = root / run
    if not (path.is_dir() and path.resolve() == path and not (path.is_junction() or root.is_junction())):
        raise ValueError('当前目录没有这个原始页面任务')
    return path


def list_raw_page_runs(output):
    raw = Path(output).resolve() / 'raw'
    if not raw.is_dir() or raw.is_symlink() or raw.is_junction():
        return []
    result = []
    for entry in raw.iterdir():
        if MOBILE_REVIEW_RUN_ID.fullmatch(entry.name) and entry.is_dir() and not (entry.is_junction() or entry.is_symlink()):
            result.append({'name': entry.name, 'modified': entry.stat().st_mtime})
    return sorted(result, key=lambda row: (row['modified'], row['name']), reverse=True)[:100]


def collect_page_fields(output, title, labels, run, stop, emit, *, device=None, max_pages=1):
    screens, skipped = [], []
    folder = Path(output).resolve()
    path = folder / f'app-page-fields-{uuid.uuid4().hex}.json'
    temporary = path.with_suffix('.part')

    def save(reason, total):
        result = {
            'source_method': SOURCE, 'name': title,
            'input_source': 'saved_android_pages' if run else 'live_android',
            'archive_run': run or None, 'field_labels': labels,
            'requested_screens': None if run else max_pages, 'total_screens': total,
            'matched_screens': len(screens), 'skipped_screens': skipped, 'screens': screens,
            'field_summary': summarize_fields(labels, screens), 'reason': reason, 'complete': False,
            'processed_at': datetime.now(timezone.utc).isoformat(),
            'identity_verification': 'unique_visible_text_match',
            'cross_screen_identity_check': 'fixed_title_position' if not run and max_pages > 1 else None,
            'report_file': str(path),
        }
        folder.mkdir(parents=True, exist_ok=True)
        try:
            temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return result

    if run:
        archive = raw_run_folder(output, run)
        files = sorted((entry for entry in archive.iterdir() if SCREEN_FILE.fullmatch(entry.name)),
                       key=lambda path: int(path.stem))
        if not files:
            raise ValueError('所选任务没有已保存的原始页面')
        for index, file in enumerate(files, 1):
            if stop.is_set():
                break
            number = int(file.stem) + 1
            try:
                with open_output_file(archive, file) as stream:
                    raw = stream.read(XML_LIMIT + 1)
                if len(raw) > XML_LIMIT:
                    raise ValueError('页面文件超过大小限制')
                result = page_fields(raw.decode('utf-8-sig'), title, labels)
            except UnmatchedTitle:
                skipped.append({'screen': number, 'reason': 'title_mismatch'})
            except (OSError, ValueError):
                skipped.append({'screen': number, 'reason': 'unreadable_screen'})
            else:
                screens.append({'screen': number, **result})
            if index % 25 == 0:
                emit(f'已复查 {index} / {len(files)} 屏')
        total = len(files)
        reason = 'read'
    else:
        if stop.is_set():
            return {'reason': 'cancelled', 'complete': False}
        if device is None:
            raise ValueError('需要配置 Android 设备')

        def checkpoint(total):
            save('in_progress', total)
            emit(f'已保存第 {total} 屏自选字段')

        reason = capture_live_fields(device, title, labels, stop, screens, skipped, checkpoint, max_pages=max_pages)
        total = len(screens) + len(skipped)
    result = save('cancelled' if stop.is_set() else reason, total)
    emit(f'已核对 {len(screens)} 屏，跳过 {len(skipped)} 屏')
    return result
