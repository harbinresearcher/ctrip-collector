"""Bind structured App detail fields to a queue item after exact address verification."""

import json
import re
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

from sight_review_navigation import DETAIL_TITLE, app_nodes, compact_address, has_visible_map_address, visible_in
from sight_snapshot import parse_sight_snapshot


DETAIL_STATUS = {'saved', 'not_observed', 'unverified', 'snapshot_too_large'}
DETAIL_IDENTITY = 'screen_title_and_exact_address'
MAX_DETAIL_BYTES = 64 * 1024
DETAIL_LIST_FIELDS = {'opening_texts', 'price_texts', 'ticket_categories', 'booking_conditions_visible',
                      'limitations', 'ranking_labels', 'admission_texts', 'booking_filters'}
DETAIL_TEXT_FIELDS = {'address_text', 'parent_sight_name', 'policy_status', 'layout', 'notice_display'}
DETAIL_FIELDS = DETAIL_LIST_FIELDS | DETAIL_TEXT_FIELDS | {'review_display', 'ticket_cards', 'shelf_tour_cards',
                                                         'complete'}
TICKET_FIELDS = {'title', 'display_price', 'booking_conditions', 'badges', 'sold_label'}


def detail_identity(queue_id, item):
    return {'queue_id': queue_id, 'kind': 'sight', 'source_channel': 'android_ui_snapshot',
            'identity_verification': DETAIL_IDENTITY,
            **{key: item[key] for key in ('object_ref', 'object_id', 'name')}}


def detail_size(snapshot):
    return len(json.dumps(snapshot, ensure_ascii=False, allow_nan=False).encode('utf-8'))


def exact_detail_address(xml, item, shown_address):
    expected = compact_address(item['address'])
    if shown_address and compact_address(shown_address) != expected:
        return None
    root = ET.fromstring(xml)
    window = root.find('node')
    titles = [node for node in app_nodes(root) if node.get('resource-id') == DETAIL_TITLE]
    if window is None or len(titles) != 1 or not visible_in(titles[0], window, read_only=True):
        return None
    header = next((node for node in root.iter('node') if titles[0] in node), None)
    if header is not None and has_visible_map_address(header, window, expected, read_only=True):
        return shown_address or item['address']
    return None


def capture_queue_detail(xml, queue_id, item):
    captured_at = datetime.now(timezone.utc).isoformat()
    try:
        parsed = parse_sight_snapshot(xml, item['name'])
        address = exact_detail_address(xml, item, parsed.get('address_text'))
    except (ET.ParseError, ValueError):
        return {'status': 'unverified'}
    if not address:
        return {'status': 'unverified'}
    snapshot = {key: value for key, value in parsed.items() if key in DETAIL_FIELDS}
    if snapshot.get('notice_display') is None:
        snapshot.pop('notice_display', None)
    snapshot.update(detail_identity(queue_id, item), address_text=address, captured_at=captured_at,
                    serialized_tree_sha256=parsed['raw_hash'])
    if detail_size(snapshot) > MAX_DETAIL_BYTES:
        return {'status': 'snapshot_too_large'}
    return {'status': 'saved', 'snapshot': snapshot}


def text_list(value):
    return isinstance(value, list) and all(isinstance(word, str) for word in value)


def valid_ticket(card, *, categorized=False):
    required = TICKET_FIELDS | {'category'} if categorized else TICKET_FIELDS
    offers = {'struck_price', 'discount_label'} if not categorized else set()
    return (isinstance(card, dict) and card.keys() in (required, required | offers)
            and all(card.get(key) is None or isinstance(card[key], str) for key in offers)
            and isinstance(card['title'], str)
            and (not categorized or isinstance(card['category'], str))
            and all(card[key] is None or isinstance(card[key], str) for key in ('display_price', 'sold_label'))
            and text_list(card['booking_conditions']) and text_list(card['badges']))


def validate_queue_detail(detail, queue_id, item):
    if not isinstance(detail, dict):
        raise ValueError('景点详情记录无效')
    status = detail.get('status')
    if not isinstance(status, str) or status not in DETAIL_STATUS:
        raise ValueError('景点详情记录状态无效')
    keys = {'status', 'snapshot'} if status == 'saved' else {'status'}
    if detail.keys() != keys:
        raise ValueError('景点详情记录字段无效')
    if status != 'saved':
        return
    snapshot = detail['snapshot']
    expected = detail_identity(queue_id, item)
    if (not isinstance(snapshot, dict) or snapshot.keys() - (expected.keys() | DETAIL_FIELDS |
                                                            {'captured_at', 'serialized_tree_sha256'})
            or any(snapshot.get(key) != value for key, value in expected.items())
            or snapshot.get('complete') is not False or detail_size(snapshot) > MAX_DETAIL_BYTES):
        raise ValueError('景点详情身份或字段无效')
    address = snapshot.get('address_text')
    digest = snapshot.get('serialized_tree_sha256')
    stamp = snapshot.get('captured_at')
    if (not isinstance(address, str) or compact_address(address) != compact_address(item['address'])
            or not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest)
            or not isinstance(stamp, str) or datetime.fromisoformat(stamp).tzinfo is None):
        raise ValueError('景点详情地址或来源无效')
    review = snapshot.get('review_display')
    if 'review_display' in snapshot and (
            not isinstance(review, dict) or review.keys() != {'score_text', 'scale_text', 'count_text'}
            or not all(isinstance(word, str) for word in review.values())):
        raise ValueError('景点详情的点评展示字段无效')
    tickets = snapshot.get('ticket_cards')
    tours = snapshot.get('shelf_tour_cards', [])
    if (not isinstance(tickets, list) or not all(valid_ticket(card) for card in tickets)
            or not isinstance(tours, list) or not all(valid_ticket(card, categorized=True) for card in tours)
            or not all(text_list(snapshot[key]) for key in DETAIL_LIST_FIELDS if key in snapshot)
            or not all(isinstance(snapshot[key], str) for key in DETAIL_TEXT_FIELDS if key in snapshot)):
        raise ValueError('景点详情的可见字段无效')
