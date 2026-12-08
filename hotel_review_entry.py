"""Check the observed App hotel-detail and review-list layouts."""
import hashlib
import re
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from app_hotel_snapshot import APP, DETAIL_PREFIX, hotel_address, hotel_header, nodes, one, texts, visible_child
from mobile_review_context import read_review_context


FILTER_MARKER = 'htl_x_htlcmtlist_tab_SubTab_exposure'
EXACT_COUNT = re.compile(r'[0-9]{1,12}')


@dataclass(frozen=True)
class HotelReviewEntry:
    initial_xml: str
    display_count: int
    detail_address: str
    detail_ui_sha256: str

    def evidence(self):
        return {'matched_display_count': self.display_count, 'detail_address': self.detail_address,
                'detail_ui_sha256': self.detail_ui_sha256}


def same_address(left, right):
    return ''.join(left.split()) == ''.join(right.split())


def checked_detail_entry(root, name, address):
    parents = {child: parent for parent in root.iter() for child in parent}
    detail, header, title_node, _, address_panel, review = hotel_header(root, parents, name)
    window = root.find('node')
    address_nodes = [node for node in nodes(address_panel) if visible_child(node, address_panel)]
    shown = hotel_address(texts(address_nodes))
    if (not shown or not visible_child(address_panel, header) or not visible_child(title_node, header)
            or not same_address(shown, address)):
        raise ValueError('酒店详情地址与填写地址不一致，或酒店名称和地址未完整显示。')
    labels = texts(node for node in nodes(review) if visible_child(node, review))
    count = one(label[:-1] for label in labels if label.endswith('条') and EXACT_COUNT.fullmatch(label[:-1]))
    if (not count or int(count) < 1 or window is None or not visible_child(detail, window)
            or not visible_child(review, header) or not visible_child(review, detail)
            or review.get('enabled') != 'true'):
        raise ValueError('酒店详情未显示可核对的点评条数，请打开酒店点评列表后手动开始。')
    digest = hashlib.sha256(ET.tostring(root, encoding='utf-8')).hexdigest()
    return review, int(count), shown, digest


def review_display_count(root):
    window = root.find('node')
    if (window is None or window.get('package') != APP or nodes(root, DETAIL_PREFIX)
            or not any(visible_child(node, window) for node in nodes(root, FILTER_MARKER))):
        return None
    context = read_review_context(root, 'hotel')
    if context['selected_filter'] not in (None, '全部'):
        return None
    raw = one(entry['display_count'] for entry in context['visible_filters'] if entry['label'] == '全部')
    return int(raw) if isinstance(raw, str) and EXACT_COUNT.fullmatch(raw) else None
