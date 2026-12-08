import csv
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from xml.etree import ElementTree as ET

from core import bounds, parse_reviews
from runner import collect, restaurant_review_screen


FIXTURE = Path(__file__).parent / 'fixtures' / 'restaurant-review-live-lingshui.xml'


def restaurant_fixture():
    _, scroll, _ = restaurant_review_screen(ET.parse(FIXTURE).getroot())
    marker = next(node for node in scroll.iter('node') if node.get('text') == '全文')
    parents = {child: node for node in scroll.iter('node') for child in node}
    card = parents[marker]
    marker_index = list(card).index(marker)
    body, shade = card[marker_index - 2:marker_index]
    return scroll, card, body, shade, marker


def parse(scroll):
    return parse_reviews(ET.tostring(scroll, encoding='unicode'), 'restaurant', locate_expansion=True)


class RestaurantReviewFullTextTests(unittest.TestCase):
    def test_real_in_card_overlay_marks_only_its_review_and_preserves_body(self):
        scroll, _, body, _, _ = restaurant_fixture()

        rows = parse(scroll)

        self.assertEqual([row['has_expand'] for row in rows], [True, False])
        self.assertEqual(rows[0]['content'], body.get('text'))
        self.assertEqual(rows[0]['body_control'], ('全文', [1276, 1372, 1393, 1451]))
        self.assertNotIn('body_control', rows[1])

    def test_first_collection_exports_the_has_expand_flag_without_tapping(self):
        xml = FIXTURE.read_text(encoding='utf-8')
        name, _, _ = restaurant_review_screen(ET.fromstring(xml))
        device = Mock()
        device.snapshot.return_value = xml
        with TemporaryDirectory() as folder:
            report = collect(device, 'restaurant', name, folder, limit=2, max_swipes=1, object_id='1')
            self.assertEqual(report['reason'], 'target_reached')
            with Path(report['sample_csv']).open(encoding='utf-8-sig', newline='') as source:
                rows = list(csv.DictReader(source))

        self.assertEqual([row['has_expand'] for row in rows], ['1', '0'])
        self.assertEqual([row['expanded_content'] for row in rows], ['', ''])
        device.run.assert_not_called()

    def test_unverified_label_is_not_treated_as_a_full_text_overlay(self):
        for attribute, value in (
            ('visible-to-user', 'false'),
            ('enabled', 'false'),
            ('package', 'other.app'),
            ('class', 'android.widget.Button'),
            ('bounds', '[1276,1572][1393,1651]'),
        ):
            with self.subTest(attribute=attribute, value=value):
                scroll, _, _, _, marker = restaurant_fixture()
                marker.set(attribute, value)

                self.assertEqual([row['has_expand'] for row in parse(scroll)], [False, False])

    def test_same_app_label_outside_the_card_and_outside_the_viewport_is_excluded(self):
        scroll, card, _, _, marker = restaurant_fixture()
        card.remove(marker)
        scroll.append(marker)
        self.assertEqual([row['has_expand'] for row in parse(scroll)], [False, False])

        scroll, _, _, _, marker = restaurant_fixture()
        left, top, right, _ = bounds(scroll)
        scroll.set('bounds', f'[{left},{top}][{right},{bounds(marker)[1]}]')
        self.assertEqual([row['has_expand'] for row in parse(scroll)], [False, False])

    def test_label_without_a_local_shade_is_not_attributed_by_text_alone(self):
        scroll, card, _, shade, _ = restaurant_fixture()
        card.remove(shade)

        self.assertEqual([row['has_expand'] for row in parse(scroll)], [False, False])
