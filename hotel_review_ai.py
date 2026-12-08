"""Save a hotel AI summary, with an optional checked round trip to the same review list."""
import logging
from subprocess import TimeoutExpired
from xml.etree import ElementTree as ET

from ai_capture import inspect_ai, matching_summary_topics, observe_expansion, persist_app_ai_summary
from core import parse_reviews
from hotel_review_entry import review_display_count
from mobile_review_context import read_review_context


logger = logging.getLogger(__name__)
SCREEN_ERRORS = (ET.ParseError, OSError, RuntimeError, ValueError, TimeoutExpired)


def review_view(xml):
    root = ET.fromstring(xml)
    count = review_display_count(root)
    if count is None:
        return None
    context = read_review_context(root, 'hotel')
    rows = parse_reviews(xml, 'hotel')
    fingerprints = tuple((row['author'], row['date'], row['content']) for row in rows)
    return count, context['selected_filter'], context['sort_order'], fingerprints


def screen(adb):
    adb.ensure_foreground()
    return adb.snapshot()


def tap(adb, stop, target):
    adb.ensure_foreground()
    if stop.is_set():
        raise InterruptedError('已取消展开酒店 AI 总结')
    adb.run('shell', 'input', 'tap', *target)


def verify_return(adb, stop, expected, preview):
    for _ in range(6):
        if stop.wait(0.4):
            return None
        xml = screen(adb)
        result, _ = inspect_ai(xml)
        if not matching_summary_topics(preview, result):
            return None
        if result['expand_entry_visible'] and review_view(xml) == expected:
            return xml
        if not result['expanded_boundary_visible']:
            return None
    return None


def expand_and_return(adb, stop, xml, preview):
    """Return the captured expansion and the separately verified review frame."""
    expected = review_view(xml)
    if expected is None or not preview['sections']:
        return None, 'review_scope_unverified', 'not_attempted', None
    try:
        current_xml = screen(adb)
        current, target = inspect_ai(current_xml)
        if (target is None or review_view(current_xml) != expected
                or not matching_summary_topics(preview, current)):
            return None, 'review_context_changed', 'unverified', None
    except SCREEN_ERRORS:
        return None, 'review_context_changed', 'unverified', None
    expanded = None
    status = 'device_unavailable'
    try:
        tap(adb, stop, target)
        expansion, status = observe_expansion(adb, stop, current)
        if expansion is not None:
            expanded_xml, expanded_summary = expansion
            expanded = expanded_xml, expanded_summary, current_xml
            _, collapse = inspect_ai(expanded_xml, choose_collapse=True)
            if collapse is not None:
                tap(adb, stop, collapse)
        restored = verify_return(adb, stop, expected, current) if not stop.is_set() else None
    except SCREEN_ERRORS:
        restored = None
    return expanded, status, 'confirmed' if restored is not None else 'unverified', restored


def save_review_summary(adb, xml, place, object_id, folder, run_id, stop, *, try_expand=False):
    try:
        summary, target = inspect_ai(xml)
    except ValueError:
        return {'status': 'not_visible'}, None
    if not (summary['sections'] or summary['lead']):
        return {'status': 'not_visible'}, None
    state = {}
    restored = preview = None
    if try_expand and target is not None:
        expanded, status, returned, restored = expand_and_return(adb, stop, xml, summary)
        state = {'expansion_status': status, 'review_return': returned}
        if expanded is not None:
            xml, summary, preview = expanded
    summary.update(state)
    try:
        stem = persist_app_ai_summary(xml, summary, place, object_id, folder, review_run_id=run_id,
                                      preview_xml=preview)
    except OSError:
        logger.exception('首屏 AI 总结写入失败')
        return {'status': 'save_failed', **state}, restored
    return {'status': 'saved', 'summary_status': summary['status'], 'source_file': stem.with_suffix('.json').name,
            'section_count': len(summary['sections']), **state}, restored
