"""Read the public review footer displayed beside a hotel gallery photo."""
import hashlib
import re
from xml.etree import ElementTree as ET

from core import APP, bounds, review_ancestry_available


RATING = re.compile(r'(?:[0-4]\.[0-9]|5\.0)')
STAY_MONTH = re.compile(r'[0-9]{4}年(?:0?[1-9]|1[0-2])月入住')
REVIEW_FIELDS = ('display_author', 'rating', 'stay_month', 'room_type', 'text_state', 'text', 'ui_sha256')


def contained(node, parent):
    x1, y1, x2, y2 = bounds(node)
    left, top, right, bottom = bounds(parent)
    return (node.get('package') == APP and node.get('visible-to-user') != 'false'
            and left <= x1 < x2 <= right and top <= y1 < y2 <= bottom)


def visible_texts(panel, parents):
    return [value for node in panel.iter('node')
            if node.get('class') == 'android.widget.TextView' and contained(node, panel)
            and review_ancestry_available(node, parents) and (value := node.get('text', '').strip())]


def fields_are_valid(review):
    author, rating, stay, room, state, text = (review.get(key) for key in REVIEW_FIELDS[:-1])
    return (isinstance(author, str) and 1 <= len(author) <= 120 and author.isprintable()
            and isinstance(rating, str) and RATING.fullmatch(rating) is not None
            and isinstance(stay, str) and STAY_MONTH.fullmatch(stay) is not None
            and isinstance(room, str) and 1 <= len(room) <= 180 and room.isprintable()
            and state in ('collapsed_preview', 'visible_text')
            and isinstance(text, str) and 1 <= len(text) <= 5000)


def visible_gallery_review(xml, position, viewer_box):
    root = ET.fromstring(xml)
    parents = {child: parent for parent in root.iter() for child in parent}
    count_label = f'{position[0]}/{position[1]}'
    counters = [node for node in root.iter('node') if node.get('package') == APP
                and node.get('class') == 'android.widget.TextView' and node.get('text', '').strip() == count_label]
    if len(counters) != 1:
        return None
    count = counters[0]
    row = parents.get(count)
    footer = parents.get(row)
    window = root.find('node')
    if (footer is None or window is None or len(footer) != 3 or len(row) != 2 or row[1] is not count
            or footer.get('class') != 'android.widget.LinearLayout' or row.get('class') != 'android.widget.LinearLayout'
            or bounds(footer)[1] < viewer_box[3] or not contained(footer, window)):
        return None
    author, heading, body = footer
    if (heading is not row or author.get('class') != 'android.widget.TextView'
            or body.get('class') != 'android.widget.ScrollView' or not contained(count, row)
            or not contained(row[0], row) or not all(contained(node, footer) for node in footer)):
        return None
    detail = visible_texts(row[0], parents)
    text = visible_texts(body, parents)
    if len(detail) != 3 or not (len(text) == 1 or (len(text) == 2 and text[1] == '全部')):
        return None
    rating, stay, room = detail
    excerpt = text[0]
    state = 'collapsed_preview' if len(text) == 2 or excerpt.endswith(('…', '...')) else 'visible_text'
    review = {'display_author': author.get('text', '').strip(), 'rating': rating, 'stay_month': stay,
              'room_type': room, 'text_state': state, 'text': excerpt}
    return review if fields_are_valid(review) else None


def stable_gallery_review(frames, position, viewer_box):
    observations = [visible_gallery_review(xml, position, viewer_box) for xml in frames]
    first = observations[0]
    if any(review != first for review in observations[1:]):
        return {'review_context_status': 'changed'}
    if not first:
        return {'review_context_status': 'unavailable'}
    return {'review_context_status': 'observed',
            'review_context': dict(first, ui_sha256=hashlib.sha256(frames[0].encode('utf-8')).hexdigest())}
